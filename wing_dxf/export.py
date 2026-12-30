"""Encode and verify flat DXFs before publishing a new output directory."""

import csv
from dataclasses import asdict, fields, replace
import hashlib
import io
import json
from pathlib import Path
import tempfile
import uuid

from ._geom import output_policy
from ._publish import rename_no_replace as _rename_no_replace

from . import VERSION
from .csv_batch import (COLUMNS as BATCH_COLUMNS, BatchError,
                        decode_csv_bytes, parse_batch_csv,
                        split_batch_sections)
from .dat_geometry import parse_dat as parse_dat_file
from .dat_geometry import (decode_dat_bytes, read_dat,
                           unified_pipe_hole_y)
from .dat_master import (DatMasterSettings, is_parameter_csv,
                         parse_parameter_csv, read_parameter_csv)
from .dat_port import (PLAN_TOLERANCE_CM, master_from_plan, master_name,
                       plan_from_row, plan_from_settings)
from .adapters import (TEAM_NAME, PROCESSING_KIND_LABELS, RequestError,
                       is_conversion_request, is_input_assignments,
                       is_processing_settings, is_team_csv,
                       legacy_identity, merge_balsa, merge_design,
                       merge_processing_inputs,
                       parse_conversion_request,
                       parse_input_assignments,
                       parse_processing_settings, parse_team_csv_rows,
                       processing_kind, read_team_csv)
from .isolation import (resolve_label_catalog, sanitized_source_name,
                        shared_error, shared_nesting, shared_tracking,
                        shared_wing, validate_label_catalog,
                        with_catalog)
from .core import (ExecutionOptions, convert_rib, encode_part,
                   nesting_payload, read_entities, records_for)
from .geometry import plan_parts, read_wing
from .master_dxf import encode_from_plan
from .gcode_settings import plan_gcode, render_gcode_preparation
from .master_csv import read_csv_masters
from .nesting import pack_parts


def _settings_surfaces(settings):
    """Stringer surfaces requested by the master settings, in order.

    Empty when the stringer notches are disabled; master conversion
    then fails, because the stringer guide is defined by the
    both-surfaces notch (see dat_port).
    """
    if not settings.stringer_enabled:
        return ()
    return (settings.stringer1_surface, settings.stringer2_surface,
            settings.stringer3_surface)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'入力JSONに同じキー {key!r} が複数あります。')
        result[key] = value
    return result


def _sha256(payload):
    return hashlib.sha256(payload).hexdigest()


INPUT_SUFFIXES = {'.csv', '.json', '.dat'}
# A folder scan takes masters only: .dat files inside a folder are
# the airfoil data referenced by the CSVs, not standalone inputs.
# A bare .dat is an input only when selected as a file.
FOLDER_SUFFIXES = {'.csv', '.json'}


_STAGE_CODES = {
    '板取り保留': ('nesting_held', 'wing'),
    '板取り': ('nesting_failed', 'wing'),
    'マスターDXF': ('master_dxf_failed', 'rib'),
    'G-code準備': ('gcode_preparation_failed', 'rib'),
}


def _error(path, message, *, rib=None, stage=None, code=None, scope=None):
    if code is None:
        code, scope = _STAGE_CODES.get(stage, ('input_failed', 'input'))
    entry = dict(input=str(path), message=str(message),
                 code=code, scope=scope)
    if rib:
        entry['rib'] = rib
    if stage:
        entry['stage'] = stage
    return entry


# Compatibility name: the legacy team identity rule lives in the
# input adapter layer (adapters.legacy_identity), not in the core.
wing_identity = legacy_identity


def _offset_mm(offset_cm):
    if offset_cm is None:
        return None
    return dict(x=round(offset_cm[0] * 10., 6),
                y=round(offset_cm[1] * 10., 6))


def _pipe_tracking(*, specified_cm, plan, reason, line=None,
                   wing=None, rib=None, message=None):
    """One pipe-hole trace entry (fixed-axis mm from the LE point)."""
    entry = dict(
        line=line, wing=wing, rib=rib,
        specified_offset_mm=_offset_mm(specified_cm),
        final_offset_mm=(_offset_mm(plan.pipe_hole_offset_cm)
                         if plan is not None
                         and plan.pipe_hole_offset_cm else None),
        reason=reason,
        warnings=list(plan.warnings) if plan is not None else [])
    if message:
        entry['message'] = str(message)
    return entry


def _finalize_failed_trace(trace, message):
    """Settle a trace in place once its row is known not to output.

    The same dict backs the manifest tracking entry and the error's
    pipe_hole record, so both always describe the same outcome
    (Issue #101): a failed row keeps its specified value, the
    rejected candidate and the grounds, while the final and adopted
    values stay unset.  Interference is recorded as the cause only
    when the refusal itself was for interference, never merely
    because a candidate exists (Issue #102).
    """
    if trace.get('final_offset_mm') is not None:
        trace['rejected_candidate_offset_mm'] = trace['final_offset_mm']
    trace['final_offset_mm'] = None
    trace['adopted_offset_mm'] = None
    trace.pop('specified_kept', None)
    trace['outcome'] = 'failed'
    text = str(message)
    hole_refusal = ('元円が' in text or '穴を配置できません' in text
                    or '干渉' in text)
    pipe_interference = any(
        'アルミパイプ穴' in warning and '干渉' in warning
        for warning in trace.get('warnings') or [])
    trace['refusal_cause'] = ('interference'
                              if hole_refusal and pipe_interference
                              else 'other')
    return trace


def _adjustment_reason(plan):
    if any('yオフセット' in warning for warning in plan.warnings):
        return 'interference_avoidance'
    return 'as_specified'


def _input_files(selections, errors, failures):
    seen = set()
    for selection in selections:
        try:
            path = Path(selection).expanduser().resolve()
            if path.is_dir():
                files = sorted(item for item in path.iterdir()
                               if item.suffix.lower() in FOLDER_SUFFIXES and item.is_file())
                if not files:
                    # Enumerated successfully and empty: nothing is
                    # missing, so this is an error notice only and
                    # does not hold nesting (仕様).
                    errors.append(_error(
                        selection,
                        'フォルダ直下にCSVまたはJSONがありません。'))
                    continue
            else:
                files = [path]
        except (OSError, RuntimeError, ValueError) as error:
            # Enumeration failed: the inputs are unknown, so treat
            # as an unidentifiable failed input and hold nesting.
            errors.append(_error(selection, error))
            failures.append(dict(input=str(selection), name=None,
                                 identity=None, message=str(error)))
            continue
        for file in files:
            try:
                file = file.resolve()
                if file not in seen:
                    seen.add(file)
                    yield file
            except (OSError, RuntimeError) as error:
                errors.append(_error(file, error))
                failures.append(dict(input=str(file), name=None,
                                     identity=None, message=str(error)))


def _read_parameter_masters(path, payload, dat_settings, entries=None,
                            dat_contents=None):
    """Generate masters from a parameter CSV and its referenced dat files."""
    masters = []
    if entries is None:
        entries = read_parameter_csv(payload)
    for rib_name, row, problem in entries:
        if problem:
            masters.append((rib_name, None, problem, False, None, None, None))
            continue
        try:
            dat_path = path.parent / row['dat']
            verified = (dat_contents or {}).get(dat_path.resolve())
            data = parse_dat_file(
                decode_dat_bytes(verified) if verified is not None
                else read_dat(dat_path))
            values = {item.name: getattr(dat_settings, item.name)
                      for item in fields(dat_settings)}
            for key, value in row.items():
                if value is not None and key in values:
                    values[key] = value
            effective = DatMasterSettings(**values)
            plan = plan_from_settings(data, row['chord_mm'] / 10., effective)
            master = master_from_plan(
                rib_name, plan,
                spar_diameter_mm=effective.spar_diameter_mm,
                stringer_surfaces=_settings_surfaces(effective),
                trailing_distance_mm=effective.trailing_distance_mm,
                dat_name=row['dat'], chord_mm=row['chord_mm'],
                pipe_diameter_mm=(effective.pipe_diameter_mm
                                  if effective.pipe_enabled else None))
            identity = wing_identity(rib_name) or (None, None)
            masters.append((rib_name, master, None, True, dict(
                plan=plan, spar_diameter_mm=effective.spar_diameter_mm,
                pipe_diameter_mm=(effective.pipe_diameter_mm
                                  if effective.pipe_enabled else None)),
                _pipe_tracking(
                    specified_cm=((effective.pipe_offset_x_mm / 10.,
                                   effective.pipe_offset_y_mm / 10.)
                                  if effective.pipe_enabled else None),
                    plan=plan if effective.pipe_enabled else None,
                    reason=(_adjustment_reason(plan)
                            if effective.pipe_enabled else 'no_pipe_hole'),
                    wing=identity[0], rib=identity[1]), None))
        except (OSError, UnicodeDecodeError, ValueError) as error:
            masters.append((rib_name, None, str(error), False, None, None, None))
    return masters


def is_batch_csv(raw):
    """True when the CSV is a two-section batch CSV.

    Rows are scanned with the CSV reader exactly as conversion
    parses them: blank lines, comments and common-setting lines
    may precede the individual-settings header, however many.
    The first row that is neither blank/comment/common-setting
    decides; a header row of another format is not a batch CSV.
    """
    if not isinstance(raw, (bytes, bytearray)):
        return False
    try:
        text = decode_csv_bytes(bytes(raw))
        reader = csv.reader(io.StringIO(text.lstrip('\ufeff'),
                                        newline=''), strict=True)
        for row in reader:
            cells = [cell.strip() for cell in row]
            if not any(cells) or cells[0].startswith('#'):
                continue
            if cells[0] == '設定名' and len(cells) >= 2 \
                    and cells[1] == '値':
                continue
            if cells[0] == 'DATファイル' \
                    and '仕上がり翼弦長（mm）' in cells:
                return True
            if cells[0] in BATCH_COLUMNS and not any(cells[2:]):
                continue  # common-setting line before the table
            return False
    except (UnicodeDecodeError, csv.Error):
        return False
    return False


def _batch_fallback(dat_settings):
    """Batch-CSV column values from resolved design settings.

    Used only where the CSV itself (common block or row) does not
    specify an item, so a processing-settings JSON or the settings
    dialog can supply what the CSV omits.  Unspecified settings
    contribute nothing, and the CSV parser reports the missing
    items instead of applying a built-in default.
    """
    if dat_settings is None:
        return {}
    values = {}

    def put(name, value):
        if value is not None:
            values[name] = str(value)

    def put_bool(name, value):
        if value is not None:
            values[name] = '1' if value else '0'

    put('後縁処理', dat_settings.closure_mode)
    put('迎角（deg）', dat_settings.angle_of_attack_deg)
    put_bool('桁穴', dat_settings.spar_enabled)
    if dat_settings.spar_position_pct is not None:
        put('桁穴位置', dat_settings.spar_position_pct / 100.)
    put('桁穴直径（mm）', dat_settings.spar_diameter_mm)
    put('桁穴オフセット垂線方向（mm）',
        dat_settings.spar_hole_offset_mm)
    put('桁穴オフセット翼弦方向（mm）',
        dat_settings.spar_chord_offset_mm)
    put_bool('アルミパイプ穴', dat_settings.pipe_enabled)
    put('アルミパイプ穴位置X（mm）', dat_settings.pipe_offset_x_mm)
    put('アルミパイプ穴位置Y（mm）', dat_settings.pipe_offset_y_mm)
    put('アルミパイプ穴直径（mm）', dat_settings.pipe_diameter_mm)
    put_bool('ストリンガー', dat_settings.stringer_enabled)
    for position in (1, 2, 3):
        pct = getattr(dat_settings, f'stringer{position}_position_pct')
        if pct is not None:
            put(f'ストリンガー位置{position}', pct / 100.)
        put(f'ストリンガー配置面{position}',
            getattr(dat_settings, f'stringer{position}_surface'))
    put('ストリンガーの一辺（mm）', dat_settings.stringer_side_mm)
    put('前縁穴の短辺（mm）', dat_settings.leading_edge_width_mm)
    put('前縁穴の長辺（mm）', dat_settings.leading_edge_length_mm)
    put_bool('オフセット', dat_settings.offset_enabled)
    put('オフセット基本（mm）', dat_settings.offset_base_mm)
    put('オフセット拡大（mm）', dat_settings.offset_wide_mm)
    put('段差余裕（mm）', dat_settings.offset_step_clearance_mm)
    put('オフセット後縁半径（mm）', dat_settings.offset_te_radius_mm)
    return values


def _read_batch_masters(path, payload, dat_settings, sections=None,
                        dat_contents=None):
    """Generate masters from a the companion tool batch CSV (Issue #80).

    The format is shared with the companion tool: each row plans the
    ported geometry from its own settings; the stringer guide is
    defined by the row's own both-surfaces notch, and only the
    trailing guide distance comes from the master-generation
    settings.  Every row is built first so the pipe-hole y offset
    can be unified across each wing (the companion tool Issue #62):
    rows sharing a wing number are one wing's ribs.
    """
    rows = parse_batch_csv(decode_csv_bytes(payload),
                           fallback=_batch_fallback(dat_settings),
                           sections=sections)

    def build(row, pipe_offset=None, pipe_adjust=True):
        dat_path = Path(row.dat_file)
        if not dat_path.is_absolute():
            dat_path = path.parent / dat_path
        verified = (dat_contents or {}).get(dat_path.resolve())
        data = parse_dat_file(
            decode_dat_bytes(verified) if verified is not None
            else read_dat(dat_path),
            first_line_is_name=row.first_line_is_name)
        return plan_from_row(
            data, row,
            trailing_distance_mm=dat_settings.trailing_distance_mm,
            pipe_offset=pipe_offset, pipe_adjust=pipe_adjust)

    plans, failed = {}, {}
    for row in rows:
        # Validate the numbers row by row before grouping: a row
        # with a blank wing/master number is excluded from the
        # pipe-hole y decision instead of failing the whole file
        # (Issue #100).
        missing = [label for label, value in
                   (('翼番号', row.wing_no), ('マスター番号', row.master_no))
                   if not (value or '').strip()]
        if missing:
            given = '、'.join(
                f'{label}「{value.strip()}」'
                for label, value in (('翼番号', row.wing_no),
                                     ('マスター番号', row.master_no))
                if (value or '').strip())
            failed[row.line] = ValueError(
                (f'{given}の' if given else '')
                + '、'.join(missing)
                + 'が空欄です。翼番号とマスター番号は'
                  '両方指定してください。')
            continue
        try:
            plans[row.line] = build(row)
        except (OSError, UnicodeDecodeError, ValueError) as error:
            failed[row.line] = error
    groups = {}
    for row in rows:
        if row.wing_no and row.pipe_hole_offset_cm is not None \
                and row.line in plans:
            # Group by the same normalised wing identity used for
            # nesting and tracking (Issue #91/#92 review): a
            # fullwidth Ａ and halfwidth A are one wing, so their
            # pipe-hole y must unify exactly as they nest together.
            # Rows whose wing cannot be identified are never grouped
            # (no unification by guesswork); they fail later and
            # hold nesting with their raw notation shown.
            identity = wing_identity(master_name(row.wing_no,
                                                 row.master_no))
            if identity is not None:
                groups.setdefault(identity[0], []).append(row)
    unified = {}
    for group in groups.values():
        if len(group) < 2:
            continue
        entries = [(plans[row.line], row.pipe_hole_offset_cm[1],
                    row.pipe_hole_diameter_cm / 2) for row in group]
        unified_y = unified_pipe_hole_y(entries, PLAN_TOLERANCE_CM)
        for row in group:
            unified[row.line] = unified_y
        if unified_y is None:
            unified_y = group[0].pipe_hole_offset_cm[1]
        for row in group:
            offset = (row.pipe_hole_offset_cm[0], unified_y)
            try:
                plans[row.line] = build(row, pipe_offset=offset,
                                        pipe_adjust=False)
            except (OSError, UnicodeDecodeError, ValueError) as error:
                failed[row.line] = error
                plans.pop(row.line, None)
    masters = []
    for row in rows:
        label = f'（{row.line}行目）'
        try:
            if row.line in failed:
                # Report the row's own failure (with its line and
                # the missing item) before naming is attempted.
                try:
                    label = master_name(row.wing_no, row.master_no)
                except ValueError:
                    pass
                raise failed[row.line]
            name = master_name(row.wing_no, row.master_no)
            label = name
            plan = plans[row.line]
            diameter = (row.spar_hole_diameter_cm * 10.
                        if row.spar_hole_diameter_cm is not None
                        else dat_settings.spar_diameter_mm)
            master = master_from_plan(
                name, plan, spar_diameter_mm=diameter,
                stringer_surfaces=tuple(row.stringer_surfaces or ()),
                trailing_distance_mm=dat_settings.trailing_distance_mm,
                dat_name=row.dat_file, chord_mm=row.target_chord_cm * 10.,
                pipe_diameter_mm=(row.pipe_hole_diameter_cm * 10.
                                  if row.pipe_hole_diameter_cm is not None
                                  else None))
            if row.pipe_hole_offset_cm is None:
                reason = 'no_pipe_hole'
            elif row.line in unified:
                reason = ('no_common_solution'
                          if unified[row.line] is None else 'unified')
            else:
                reason = _adjustment_reason(plan)
            identity = wing_identity(name) or (None, None)
            trace = _pipe_tracking(
                specified_cm=row.pipe_hole_offset_cm, plan=plan,
                reason=reason, line=row.line,
                wing=identity[0], rib=identity[1])
            if reason == 'no_common_solution':
                # The adopted value is the first row's specified y,
                # not this row's: keep both distinguishable.
                trace['adopted_offset_mm'] = trace['final_offset_mm']
                trace['specified_kept'] = (
                    trace['specified_offset_mm']
                    == trace['final_offset_mm'])
            masters.append((name, master, None, True, dict(
                plan=plan, spar_diameter_mm=diameter,
                pipe_diameter_mm=(row.pipe_hole_diameter_cm * 10.
                                  if row.pipe_hole_diameter_cm is not None
                                  else None)),
                trace, None))
        except (OSError, UnicodeDecodeError, ValueError) as error:
            identity = wing_identity(label)
            if identity is None:
                # Keep whatever identification the row does carry
                # (e.g. wing number given, master number blank).
                wing_no = (row.wing_no or '').strip()
                master_no = (row.master_no or '').strip()
                identity = (
                    f'{wing_no}番翼' if wing_no else None,
                    int(master_no) if master_no.isdigit() else None)
            trace = _pipe_tracking(
                specified_cm=row.pipe_hole_offset_cm,
                plan=plans.get(row.line),
                reason='row_failed', line=row.line,
                wing=identity[0], rib=identity[1], message=error)
            _finalize_failed_trace(trace, error)
            if row.line in unified and unified[row.line] is None:
                trace['unification'] = 'no_common_solution'
            masters.append((label, None, f'{row.line}行目: {error}',
                            False, None, trace, None))
    return masters


def _read_direct_dat(path, dat_settings):
    """Generate one master from a bare .dat file (Issue #80).

    The chord length and the master name come from the
    master-generation settings (default chord, default wing/master
    numbers), because a bare dat file carries neither.
    """
    if dat_settings.default_chord_mm is None:
        raise ValueError(
            '形状入力が未指定です。不足項目: design.default_chord_mm'
            '（dat直接入力の翼弦長）。処理設定JSONまたは設定画面で'
            '指定してください。')
    name = master_name(dat_settings.default_wing_no,
                       dat_settings.default_master_no)
    data = parse_dat_file(read_dat(path))
    plan = plan_from_settings(data, dat_settings.default_chord_mm / 10.,
                              dat_settings)
    master = master_from_plan(
        name, plan, spar_diameter_mm=dat_settings.spar_diameter_mm,
        stringer_surfaces=_settings_surfaces(dat_settings),
        trailing_distance_mm=dat_settings.trailing_distance_mm,
        dat_name=path.name, chord_mm=dat_settings.default_chord_mm,
        pipe_diameter_mm=(dat_settings.pipe_diameter_mm
                          if dat_settings.pipe_enabled else None))
    identity = wing_identity(name) or (None, None)
    return [(name, master, None, True, dict(
        plan=plan, spar_diameter_mm=dat_settings.spar_diameter_mm,
        pipe_diameter_mm=(dat_settings.pipe_diameter_mm
                          if dat_settings.pipe_enabled else None)),
        _pipe_tracking(
            specified_cm=((dat_settings.pipe_offset_x_mm / 10.,
                           dat_settings.pipe_offset_y_mm / 10.)
                          if dat_settings.pipe_enabled else None),
            plan=plan if dat_settings.pipe_enabled else None,
            reason=(_adjustment_reason(plan)
                    if dat_settings.pipe_enabled else 'no_pipe_hole'),
            wing=identity[0], rib=identity[1]), None)]


def _read_team_masters(path, payload, dat_settings, balsa_settings, team=None,
                       assigned_team=None, parsed=None,
                       dat_contents=None):
    """Generate masters from the hypothetical team CSV (Issue #104).

    Identity and label strokes come from the adapter's explicit
    columns; the display name is never parsed.  Geometry uses the
    same plan/master conversion as the parameter-CSV route.
    """
    requests, diagnostics = read_team_csv(
        path, payload, dat_settings, balsa_settings, team=team,
        assigned_team=assigned_team, parsed=parsed,
        dat_contents=dat_contents)
    masters = []
    for diagnostic in diagnostics:
        if diagnostic.code == 'label_missing':
            continue  # surfaced via meta notices on the rib
        masters.append((
            diagnostic.identity.display_name
            if diagnostic.identity else path.name,
            None, diagnostic.message, False, None, None,
            dict(identity=diagnostic.identity,
                 code=diagnostic.code, scope=diagnostic.scope,
                 row=(diagnostic.source.row
                      if diagnostic.source else None))))
    notices = {}
    for diagnostic in diagnostics:
        if diagnostic.code == 'label_missing' and diagnostic.identity:
            notices.setdefault(
                (diagnostic.identity.wing_id,
                 diagnostic.identity.rib_id), []).append(
                     diagnostic.message)
    for request in requests:
        identity = request.identity
        meta = dict(
            identity=identity, strokes=request.label_strokes,
            explicit_team=request.explicit_team,
            notices=notices.get((identity.wing_id, identity.rib_id), []))
        try:
            design = request.design
            plan = plan_from_settings(
                request.airfoil, request.chord_mm / 10., design)
            master = master_from_plan(
                identity.display_name, plan,
                spar_diameter_mm=design.spar_diameter_mm,
                stringer_surfaces=_settings_surfaces(design),
                trailing_distance_mm=design.trailing_distance_mm,
                dat_name=sanitized_source_name(request.source.input_id),
                chord_mm=request.chord_mm,
                pipe_diameter_mm=(design.pipe_diameter_mm
                                  if design.pipe_enabled else None))
            masters.append((identity.display_name, master, None, True,
                            dict(plan=plan,
                                 spar_diameter_mm=design.spar_diameter_mm,
                                 pipe_diameter_mm=(
                                     design.pipe_diameter_mm
                                     if design.pipe_enabled else None)),
                            None, meta))
        except (OSError, UnicodeDecodeError, ValueError) as error:
            masters.append((identity.display_name, None,
                            f'{request.source.row}行目: {error}',
                            False, None, None, meta))
    return masters


def _read_request_masters(path, data):
    """Masters from a conversion-request JSON (Issue #105).

    Shape data and processing settings stay separate: each rib
    carries its RequestItem in meta, and _prepare_wings resolves
    design/label/balsa/nesting against standalone processing
    settings and GUI/CLI settings by the documented priority,
    then converts through core.convert_rib.
    """
    items, diagnostics, _processing = parse_conversion_request(
        data, input_id=path.name)
    masters = []
    for diagnostic in diagnostics:
        masters.append((
            diagnostic.identity.display_name
            if diagnostic.identity else path.name,
            None, diagnostic.message, False, None, None,
            dict(identity=diagnostic.identity,
                 code=diagnostic.code, scope=diagnostic.scope)))
    for item in items:
        identity = item.request.identity
        meta = dict(identity=identity, request_item=item, notices=[],
                    explicit_team=item.request.explicit_team)
        masters.append((identity.display_name, None, None, False,
                        None, None, meta))
    return masters


def _read_masters(path, dat_settings=None, balsa_settings=None, *, team=None,
                  assigned_team=None, payload=None, inspection=None,
                  dat_contents=None):
    if path.suffix.lower() not in INPUT_SUFFIXES:
        raise ValueError('マスターはCSV、JSONまたはdatを選択してください。')
    if dat_settings is None:
        dat_settings = DatMasterSettings()
    if payload is None:
        payload = path.read_bytes()
    suffix = path.suffix.lower()
    if suffix == '.dat':
        masters = _read_direct_dat(path, dat_settings)
    elif suffix == '.csv':
        fmt = inspection['format'] if inspection else None
        if fmt == 'team' or (fmt is None and is_team_csv(payload)):
            masters = _read_team_masters(
                path, payload, dat_settings, balsa_settings, team=team,
                assigned_team=assigned_team,
                parsed=inspection['parsed'] if inspection else None,
                dat_contents=dat_contents)
        elif fmt == 'batch' or (fmt is None and is_batch_csv(payload)):
            masters = _read_batch_masters(
                path, payload, dat_settings,
                sections=inspection['parsed'] if inspection else None,
                dat_contents=dat_contents)
        elif fmt == 'parameter' or (fmt is None
                                    and is_parameter_csv(payload)):
            masters = _read_parameter_masters(
                path, payload, dat_settings,
                entries=(inspection['parsed'][0]
                         if inspection else None),
                dat_contents=dat_contents)
        else:
            masters = [(name, data, problem, False, None, None, None)
                       for name, data, problem in read_csv_masters(payload)]
    else:
        data = json.loads(payload, object_pairs_hook=_unique_object)
        if is_conversion_request(data):
            masters = _read_request_masters(path, data)
        elif is_processing_settings(data) or is_input_assignments(data):
            # Standalone processing settings carry no shapes; they
            # are collected by _prepare_wings before this point.
            masters = []
        else:
            masters = [(data.get('name') if isinstance(data, dict) else None, data, None, False, None, None, None)]
    return _sha256(payload), masters


def _failure_identity(rib_name, meta):
    identity = (meta or {}).get('identity')
    if identity is not None:
        return (f'{identity.team}/{identity.wing_id}',
                identity.rib_id)
    return wing_identity(rib_name)


def _encode_parts(wing, parts, meta=None, payloads=None, balsa=None):
    identity = (meta or {}).get('identity')
    for part in parts:
        if identity is not None:
            stem = (identity.output_name
                    + output_policy.OUTPUT_FOLDERS[part.kind])
        else:
            stem = output_policy.output_name(wing.name, part.kind)
        if any(character in '/\\<>:"|?*' or ord(character) < 32 for character in stem):
            raise ValueError('翼データ名に保存名として使用できない文字があります。')
        payload = (payloads[part.kind] if payloads is not None
                   else encode_part(part, balsa))
        yield part, stem, payload


def _collect_processing(files, errors, failures):
    """Standalone processing-settings JSON among the inputs (#105).

    Shape data and processing settings are separate inputs: a
    processing-settings JSON selected next to shape inputs applies
    to the whole batch and outranks GUI/CLI settings.  The unified
    kind and the three per-process kinds (#107: rib, triangle
    balsa, support balsa) may be combined; they merge item by
    item, and an item specified with different values by several
    files is ambiguous, diagnosed, and not applied.
    Returns (processing, entries, skip_paths, fatal) where entries
    is a list of (path, kind, processing) actually read.  A fatal
    result means an explicit processing input failed, or a broken
    JSON whose purpose cannot be determined safely was selected:
    generation stops entirely and never falls back to PC/legacy
    settings.  Only a determinably shape-only failure (a parseable
    shape document with invalid geometry, a bad CSV row, ...) keeps
    the partial-success route.
    """
    found = []
    skip = set()
    for path in files:
        if path.suffix.lower() != '.json':
            continue
        try:
            raw = path.read_bytes()
            data = json.loads(raw, object_pairs_hook=_unique_object)
        except OSError:
            # A selected JSON that cannot even be read (e.g. the
            # registered default processing JSON was moved away)
            # is a processing-condition failure: stop, never fall
            # back to PC settings of another team.
            errors.append(_error(
                path, '選択されたJSONを読み取れません。'
                '処理設定の欠落として生成を停止します。',
                code='input_processing_unreadable', scope='input'))
            failures.append(dict(input=str(path), name=None,
                                 identity=None,
                                 message='選択されたJSONを読み取れません。'))
            return None, [], set(files), True
        except ValueError:
            # A broken JSON (empty, one character, truncated, any
            # file name) may have been the rule/processing input:
            # its purpose cannot be determined safely from what
            # remains, so never degrade into the legacy route
            # with PC settings.
            errors.append(_error(
                path, 'JSONを読み取れません。用途を安全に判定'
                'できないため、旧設定へは移行せず生成を停止します。',
                code='input_processing_unreadable', scope='input'))
            failures.append(dict(
                input=str(path), name=None, identity=None,
                message='JSONを読み取れません。'))
            return None, [], set(files), True
        if is_input_assignments(data):
            continue  # collected by _collect_assignments
        if not is_processing_settings(data):
            if isinstance(data, dict) and 'team' in data:
                errors.append(_error(path, 'チーム用ルールのkindが不正です。'))
                return None, [], set(files), True
            continue
        skip.add(path)
        try:
            found.append((path, processing_kind(data),
                          parse_processing_settings(data)))
        except RequestError as error:
            # An explicit processing-settings input that fails to
            # parse stops the run; PC settings never fill in.
            errors.append(_error(path, error, code=error.code,
                                 scope='input'))
            failures.append(dict(input=str(path), name=None,
                                 identity=None, message=str(error)))
            return None, [], set(files), True
    if not found:
        return None, [], skip, False
    if any(rule and rule.team for _, _, rule in found):
        if len(found) != 1:
            errors.append(_error(found[0][0], 'チーム用ルールは1回につき1ファイルだけ選択してください。',
                                 code='input_ambiguous_processing', scope='input'))
            return None, [], set(files), True
        return found[0][2], found, skip, False
    merged, diagnostics = merge_processing_inputs(
        [(path.name, kind, processing)
         for path, kind, processing in found])
    for code, message in diagnostics:
        errors.append(_error(found[0][0], message, code=code,
                             scope='input'))
    return merged, found, skip, False


def _collect_assignments(files, errors, failures):
    """Local input-assignment documents among the inputs.

    Returns (assignments, skip, blocked, verified) where
    assignments maps a resolved input path to (team,
    expected_sha256, document_path) and verified maps it to the
    exact bytes whose hash matched.  Conversion consumes those
    verified bytes, so the content that was checked is the
    content that is converted.  Every listed file (shape inputs
    and referenced DAT alike) is hash checked here; a stale entry
    invalidates its whole document, so an edited input never
    keeps an old team confirmation.
    """
    assignments = {}
    skip = set()
    blocked = set()
    verified = {}
    for path in files:
        if path.suffix.lower() != '.json':
            continue
        try:
            data = json.loads(path.read_bytes(),
                              object_pairs_hook=_unique_object)
        except (OSError, ValueError):
            continue
        if not is_input_assignments(data):
            continue
        skip.add(path)
        try:
            team, entries = parse_input_assignments(data, path.parent)
        except RequestError as error:
            errors.append(_error(path, error, code=error.code,
                                 scope='input'))
            failures.append(dict(input=str(path), name=None,
                                 identity=None, message=str(error)))
            continue
        stale = []
        contents = {}
        for target, digest in entries.items():
            try:
                contents[target] = target.read_bytes()
                actual = _sha256(contents[target])
            except OSError:
                actual = None
            if actual != digest:
                stale.append(target)
        if stale:
            message = ('入力一覧JSONの確認後に変更されたファイルが'
                       'あります。所属の確認は無効です。'
                       '内容を確認して入力一覧を作り直してください: '
                       + '、'.join(str(item) for item in stale))
            errors.append(_error(path, message,
                                 code='input_assignment_stale',
                                 scope='input'))
            failures.append(dict(input=str(path), name=None,
                                 identity=None, message=message))
            # Every file the stale document vouched for is
            # blocked: an explicit TeamID does not override a
            # failed assignment check, and a changed referenced
            # DAT blocks the inputs that depend on it (below).
            blocked.update(entries)
            continue
        for target, digest in entries.items():
            previous = assignments.get(target)
            if previous is not None and previous[0] != team:
                message = ('同じ入力が複数のチームへ割り当てられて'
                           f'います: {target}')
                errors.append(_error(path, message,
                                     code='input_assignment_stale',
                                     scope='input'))
                failures.append(dict(input=str(path), name=None,
                                     identity=None, message=message))
                assignments.pop(target, None)
                blocked.add(target)
                continue
            assignments[target] = (team, digest, path)
            verified[target] = contents[target]
    return assignments, skip, blocked, verified


def _inspect_csv(path, payload):
    """One format-specific parse shared by checking and conversion.

    Returns a dict with the detected format ('team', 'batch',
    'parameter' or 'master'), the parsed structure conversion
    will consume, the referenced DAT files as (resolved path,
    original line) pairs, and a parse error message or None.
    Columns, rows and reference paths are determined here, by the
    same reader conversion uses: leading blank/whitespace lines
    and a common-settings block before a batch table are part of
    that parse, never a second guess.  A parse failure is reported
    as an error, never as "no references".
    """
    inspection = dict(format='master', parsed=None, references=[],
                      error=None)
    try:
        if is_team_csv(payload):
            parsed = parse_team_csv_rows(payload)
            inspection.update(format='team', parsed=parsed)
            for line, values in parsed[1]:
                name = values.get('AirfoilFile', '')
                if name:
                    inspection['references'].append(
                        ((path.parent / name).resolve(), line))
        elif is_batch_csv(payload):
            sections = split_batch_sections(decode_csv_bytes(payload))
            inspection.update(format='batch', parsed=sections)
            _common, index, data_rows = sections
            column = index['DATファイル']
            for line, row in data_rows:
                if column < len(row) and row[column].strip():
                    name = row[column].strip()
                    dat_path = Path(name)
                    if not dat_path.is_absolute():
                        dat_path = path.parent / dat_path
                    inspection['references'].append(
                        (dat_path.resolve(), line))
        elif is_parameter_csv(payload):
            parsed = parse_parameter_csv(payload)
            inspection.update(format='parameter', parsed=parsed)
            for line, name in parsed[1]:
                inspection['references'].append(
                    ((path.parent / name).resolve(), line))
    except (BatchError, UnicodeDecodeError, ValueError) as error:
        inspection['error'] = str(error)
        inspection['references'] = []
    # De-duplicate by path, keeping the first referencing line.
    seen = set()
    unique = []
    for item, line in inspection['references']:
        if item not in seen:
            seen.add(item)
            unique.append((item, line))
    inspection['references'] = unique
    return inspection


def _effective_processing(meta, standalone, balsa_settings):
    """(balsa, nesting-or-absent) for one rib by priority (#105).

    Standalone processing input > processing embedded in a
    conversion request > GUI/CLI settings.  There are no built-in
    defaults; unspecified required items error as missing.  Nesting
    returns the _ABSENT sentinel when no JSON specifies it, so the
    caller falls back to the batch nesting settings; explicit
    null means no nesting for that rib's wing.
    """
    from .adapters import _ABSENT
    item = (meta or {}).get('request_item')
    embedded = item.processing if item is not None else None
    balsa = merge_balsa(
        balsa_settings,
        embedded.balsa if embedded else None,
        standalone.balsa if standalone else None)
    nesting = _ABSENT
    if embedded is not None and embedded.nesting is not _ABSENT:
        nesting = embedded.nesting
    if standalone is not None and standalone.nesting is not _ABSENT:
        nesting = standalone.nesting
    return balsa, nesting


def _convert_request_item(item, meta, standalone, balsa_settings,
                          dat_settings, effective_balsa):
    """Resolve one conversion-request rib and convert via core."""
    request = item.request
    embedded = item.processing
    design = merge_design(
        dat_settings,
        embedded.design if embedded else None,
        standalone.design if standalone else None,
        item.design_partial)
    label_kind, label_value = item.label_spec
    if label_kind == 'strokes':
        strokes = label_value
    elif label_kind == 'key' and label_value.isdigit():
        strokes = tuple(effective_balsa.strokes_for(
            int(label_value), 0.))
    else:
        strokes = ()
    request = replace(request, design=design,
                      label_strokes=strokes)
    result = convert_rib(
        request, ExecutionOptions(balsa=effective_balsa))
    trace = None
    if request.kind == 'airfoil' and result.plan is not None:
        identity = request.identity
        trace = _pipe_tracking(
            specified_cm=((design.pipe_offset_x_mm / 10.,
                           design.pipe_offset_y_mm / 10.)
                          if design.pipe_enabled else None),
            plan=result.plan if design.pipe_enabled else None,
            reason=(_adjustment_reason(result.plan)
                    if design.pipe_enabled else 'no_pipe_hole'),
            line=request.source.row,
            wing=f'{identity.team}/{identity.wing_id}',
            rib=identity.rib_id)
    return result, trace


def _independent_processing(meta, standalone):
    """(balsa, nesting) from standalone+embedded processing only.

    Returns None unless those inputs alone supply every required
    balsa/design item, i.e. the rib is self-contained and PC
    settings (whatever team they belong to, including unowned)
    are not needed at all.  Nesting may be _ABSENT, meaning the
    caller must use explicit no-nesting instead of PC nesting.
    """
    from .adapters import _ABSENT
    item = (meta or {}).get('request_item')
    embedded = item.processing if item is not None else None
    balsa = merge_balsa(
        None, embedded.balsa if embedded else None,
        standalone.balsa if standalone else None)
    design = merge_design(
        None, embedded.design if embedded else None,
        standalone.design if standalone else None,
        item.design_partial if item is not None else None)
    try:
        balsa.require_complete()
        design.require_complete()
    except ValueError:
        return None
    nesting = _ABSENT
    if embedded is not None and embedded.nesting is not _ABSENT:
        nesting = embedded.nesting
    if standalone is not None and standalone.nesting is not _ABSENT:
        nesting = standalone.nesting
    return balsa, nesting


def _prepare_wings(selections, errors, failures, tracking,
                   balsa_settings, gcode_settings, dat_settings,
                   notices=None, batch_info=None,
                   label_catalogs=None, settings_team=None):
    # Snapshot every setting at generation start: later GUI team
    # switches or registry edits cannot affect this run.
    label_catalogs = dict(label_catalogs or {})
    files = list(_input_files(selections, errors, failures))
    if batch_info is not None:
        batch_info['input_index'] = {
            str(path): index + 1 for index, path in enumerate(files)}
    standalone, standalone_entries, skip, fatal = \
        _collect_processing(files, errors, failures)
    if fatal:
        # Explicit processing failure / undeterminable broken
        # JSON: stop before any catalog or shape is read, so no
        # PC setting of any team is adopted.
        return
    assignments, assignment_skip, assignment_blocked, verified = \
        _collect_assignments(files, errors, failures)
    skip = skip | assignment_skip
    team = standalone.team if standalone else None
    if batch_info is not None:
        batch_info['team'] = team
    if standalone_entries:
        if batch_info is not None:
            # Shared record: kind and input number only, never the
            # file name or path (allowlist manifest).
            indices = [batch_info['input_index'][str(path)]
                       for path, _kind, _processing
                       in standalone_entries]
            batch_info['processing_settings_input'] = (
                indices[0] if len(indices) == 1 else indices)
            batch_info['processing_settings_inputs'] = [
                dict(kind=kind, input_index=index,
                     **({'team': team} if team else {}))
                for (_path, kind, _processing), index
                in zip(standalone_entries, indices)]
        if notices is not None:
            for path, kind, _processing in standalone_entries:
                notices.append(
                    f'{PROCESSING_KIND_LABELS[kind]} {path.name} '
                    'を適用しました（GUI／CLI設定より優先）。')
    # Resolve manufacturing settings per rib, after the rib's
    # team and the settings owner are both known.  The label
    # catalog is only opened for a team whose rib is actually
    # accepted: an unowned or other-team PC catalog is never
    # opened for an explicit-TeamID input.
    #
    # Team rule: the rule alone supplies design/balsa/nesting;
    # PC settings are never merged in.
    #
    # No rule: a rib with an explicit team (TeamID column,
    # identity.team, or an input assignment) may use PC settings
    # only when their owner is that same team.  Otherwise it
    # needs independent standalone/embedded processing that is
    # complete on its own; failing that it is refused.  A rib
    # with no explicit team keeps the legacy route.
    catalog_cache = {}

    def catalog_for(rib_team):
        """Validated catalog path for an accepted rib, or None.

        Raises ValueError for an explicitly registered catalog
        that is missing/broken.  Results are cached per team.
        """
        if rib_team in catalog_cache:
            result = catalog_cache[rib_team]
            if isinstance(result, ValueError):
                raise result
            return result
        path = resolve_label_catalog(
            rib_team, label_catalogs, balsa_settings, settings_team)
        try:
            path = validate_label_catalog(path)
        except ValueError as error:
            catalog_cache[rib_team] = error
            raise
        catalog_cache[rib_team] = path
        return path

    if team is not None:
        effective_dat = merge_design(None, standalone.design)
        read_balsa = with_catalog(
            merge_balsa(None, standalone.balsa), None)
        pc_balsa = read_balsa
        pc_dat = effective_dat
        if settings_team != team:
            gcode_settings = None
        if batch_info is not None:
            batch_info['nesting_settings'] = standalone.nesting
    else:
        effective_dat = merge_design(
            dat_settings, standalone.design if standalone else None)
        # PC values without their catalog: the catalog is resolved
        # per rib in catalog_for, never during the read phase.
        pc_balsa = (with_catalog(balsa_settings, None)
                    if balsa_settings is not None else None)
        read_balsa = with_catalog(merge_balsa(
            pc_balsa, standalone.balsa if standalone else None), None)
        pc_dat = dat_settings
    for path in files:
        if path in skip:
            continue
        assigned = assignments.get(path)
        assigned_team = assigned[0] if assigned else None
        # One format-specific parse per CSV, shared by the
        # assignment check below and by conversion.  The payload
        # is the assignment-verified bytes when this input was
        # listed, so checked content is converted content.
        payload = verified.get(path)
        inspection = None
        referenced = []
        reference_lines = {}
        if path.suffix.lower() == '.csv':
            if payload is None:
                try:
                    payload = path.read_bytes()
                except OSError as error:
                    errors.append(_error(path, error))
                    failures.append(dict(
                        input=str(path), name=None, identity=None,
                        message=str(error)))
                    continue
            inspection = _inspect_csv(path, payload)
            if inspection['error'] is not None:
                # Parse failure is not "no references": the
                # assignment of this input cannot be confirmed,
                # so stop before conversion with a diagnostic.
                message = ('CSVを解析できないため所属を確認でき'
                           f'ません。変換前に停止します: '
                           f"{inspection['error']}")
                errors.append(_error(path, message))
                failures.append(dict(
                    input=str(path), name=None, identity=None,
                    message=message))
                continue
            referenced = [item for item, _line
                          in inspection['references']]
            reference_lines = dict(inspection['references'])
        if path in assignment_blocked or any(
                item in assignment_blocked for item in referenced):
            # Assignment check failed for this input or a DAT it
            # depends on: exclude before conversion even when an
            # explicit TeamID is present.
            if not any(e.get('code') == 'input_assignment_stale'
                       for e in errors):
                errors.append(_error(
                    path, '入力一覧の確認に失敗した入力です。',
                    code='input_assignment_stale', scope='input'))
            failures.append(dict(
                input=str(path), name=None, identity=None,
                message='入力一覧の確認に失敗したため除外しました。'))
            continue
        if assigned_team is not None and team is not None \
                and assigned_team != team:
            # Input assignment contradicts the team rule: refuse
            # before conversion; the other team's name/path stay
            # out of the shared output (no output for this input).
            message = ('入力一覧のチームがルールのチームと'
                       '一致しません。所属が矛盾する入力を除外します。')
            errors.append(_error(
                path, message, code='input_team_mismatch',
                scope='input'))
            failures.append(dict(
                input=str(path), name=None, identity=None,
                message=message))
            continue
        referenced_teams = {assignments[item][0]
                            for item in referenced
                            if item in assignments}
        # A referenced DAT's assignment is explicit team evidence
        # for this input: it must not contradict the rule, the
        # input's own assignment, or the PC settings owner, and
        # references must not disagree among themselves.
        expected_team = assigned_team or team or settings_team
        if len(referenced_teams) > 1 or (
                expected_team is not None and any(
                    item_team != expected_team
                    for item_team in referenced_teams)):
            message = ('参照するDATの入力一覧のチームが、入力の'
                       '所属と一致しません。所属が矛盾する入力を'
                       '除外します。')
            entry = _error(path, message, code='input_team_mismatch',
                           scope='input')
            bad = [reference_lines[item] for item in referenced
                   if item in assignments
                   and assignments[item][0] != expected_team] or \
                [reference_lines[item] for item in referenced
                 if item in assignments]
            if bad:
                entry['row'] = min(bad)
            errors.append(entry)
            failures.append(dict(
                input=str(path), name=None, identity=None,
                message=message))
            continue
        if assigned_team is not None:
            missing = [item for item in referenced
                       if assignments.get(item, (None,))[0]
                       != assigned_team]
            if missing:
                message = ('入力一覧で承認する入力は、参照するDATも'
                           '同じチームで一覧に記載してください。'
                           '未登録の参照DATがあります。')
                entry = _error(
                    path, message,
                    code='input_assignment_incomplete', scope='input')
                entry['row'] = min(reference_lines[item]
                                    for item in missing)
                errors.append(entry)
                failures.append(dict(
                    input=str(path), name=None, identity=None,
                    message=message))
                continue
        try:
            digest, masters = _read_masters(
                path, effective_dat, read_balsa, team=team,
                assigned_team=assigned_team, payload=payload,
                inspection=inspection, dat_contents=verified)
        except RequestError as error:
            errors.append(_error(path, error, code=error.code,
                                 scope='input'))
            failures.append(dict(input=str(path), name=None,
                                 identity=None, message=str(error)))
            continue
        except (OSError, ValueError, OverflowError, RecursionError) as error:
            errors.append(_error(path, error))
            failures.append(dict(input=str(path), name=None,
                                 identity=None, message=str(error)))
            continue
        for (rib_name, data, problem, generated, dxf_source, trace,
                 meta) in masters:
            meta = dict(meta or {})
            identity = meta.get('identity')
            if team and identity and identity.team != team:
                message = f'入力のチームID {identity.team} がルールの {team} と一致しません。'
                entry = _error(path, message, rib=rib_name,
                               code='input_team_mismatch', scope='rib')
                if meta.get('row') is not None:
                    entry['row'] = meta['row']
                errors.append(entry)
                failures.append(dict(input=str(path), name=rib_name,
                                     identity=_failure_identity(rib_name, meta), message=message))
                continue
            if team and identity is None and assigned_team != team:
                # ID-less legacy input under a team rule: explicit
                # assignment is required; the selected rule never
                # adopts it implicitly.
                code = ('input_team_mismatch' if assigned_team
                        else 'input_team_unassigned')
                message = (
                    'チームIDを持たない入力です。チーム用ルール使用時は'
                    '入力一覧JSON（相対パスと内容ハッシュ）で所属を'
                    '明示してください。ファイル名やフォルダ名からは'
                    '推定しません。')
                errors.append(_error(path, message, rib=rib_name,
                                     code=code, scope='rib'))
                failures.append(dict(
                    input=str(path), name=rib_name,
                    identity=_failure_identity(rib_name, meta),
                    message=message))
                continue
            explicit_team = meta.get('explicit_team')
            if assigned_team is not None and explicit_team \
                    and assigned_team != explicit_team:
                # Input assignment contradicts the rib's explicit
                # TeamID / identity.team: refuse before conversion.
                message = ('入力一覧のチームが入力のチームIDと'
                           '一致しません。所属が矛盾するリブを'
                           '除外します。')
                entry = _error(path, message, rib=rib_name,
                               code='input_team_mismatch', scope='rib')
                if meta.get('row') is not None:
                    entry['row'] = meta['row']
                errors.append(entry)
                failures.append(dict(
                    input=str(path), name=rib_name,
                    identity=_failure_identity(rib_name, meta),
                    message=message))
                continue
            if referenced_teams and explicit_team and any(
                    item_team != explicit_team
                    for item_team in referenced_teams):
                message = ('参照するDATの入力一覧のチームが、'
                           '入力のチームIDと一致しません。所属が'
                           '矛盾するリブを除外します。')
                errors.append(_error(
                    path, message, rib=rib_name,
                    code='input_team_mismatch', scope='rib'))
                failures.append(dict(
                    input=str(path), name=rib_name,
                    identity=_failure_identity(rib_name, meta),
                    message=message))
                continue
            rib_team = (team or explicit_team or assigned_team
                        or (next(iter(referenced_teams))
                            if len(referenced_teams) == 1 else None))
            independent = None
            pc_allowed = True
            if team is None and rib_team is not None \
                    and settings_team != rib_team:
                # Explicit team, but the PC settings belong to
                # another team or to no known team: they must not
                # be adopted.  Only complete standalone/embedded
                # processing (self-contained input) may proceed,
                # without any PC value, catalog, nesting or
                # G-code preparation.
                independent = _independent_processing(meta, standalone)
                if independent is None:
                    if settings_team:
                        message = (f'入力のチームID {rib_team} が'
                                   f'設定の所有チーム {settings_team} と'
                                   '一致しません。')
                    else:
                        message = (f'入力のチームID {rib_team} に対して、'
                                   '所有チームが不明なPC設定は使えません。'
                                   'チーム用ルール、所有チームを設定した'
                                   'PC設定、または自己完結した処理設定を'
                                   '指定してください。')
                    entry = _error(path, message, rib=rib_name,
                                   code='input_team_mismatch',
                                   scope='rib')
                    if meta.get('row') is not None:
                        entry['row'] = meta['row']
                    errors.append(entry)
                    failures.append(dict(
                        input=str(path), name=rib_name,
                        identity=_failure_identity(rib_name, meta),
                        message=message))
                    continue
                pc_allowed = False
            item_check = meta.get('request_item')
            if team and item_check is not None \
                    and item_check.processing is not None:
                message = ('変換要求JSONの埋め込み処理設定は'
                           'チーム用ルールと併用できません。'
                           'ルール側へ一本化してください。')
                errors.append(_error(
                    path, message, rib=rib_name,
                    code='input_processing_mixed', scope='rib'))
                failures.append(dict(
                    input=str(path), name=rib_name,
                    identity=_failure_identity(rib_name, meta),
                    message=message))
                continue
            from .adapters import _ABSENT
            if independent is not None:
                effective_balsa, effective_nesting = independent
                if effective_nesting is _ABSENT:
                    # No PC nesting for a self-contained rib.
                    effective_nesting = None
            else:
                effective_balsa, effective_nesting = \
                    _effective_processing(meta, standalone, pc_balsa)
            try:
                catalog_path = catalog_for(rib_team)
            except ValueError as error:
                errors.append(_error(
                    path, error, rib=rib_name,
                    code='label_catalog_invalid', scope='rib'))
                failures.append(dict(
                    input=str(path), name=rib_name,
                    identity=_failure_identity(rib_name, meta),
                    message=str(error)))
                continue
            effective_balsa = with_catalog(effective_balsa, catalog_path)
            meta['balsa_settings'] = effective_balsa
            if effective_nesting is not _ABSENT:
                meta['nesting_settings'] = effective_nesting
            # Label strokes are resolved only now, with the catalog
            # registered for this rib's team (read phase opened
            # no catalog).  Drop the provisional label-missing
            # notice when strokes were found.
            if identity is not None and meta.get('request_item') is None:
                mark_key = identity.mark_key or ''
                strokes = (tuple(effective_balsa.strokes_for(
                    int(mark_key), 0.)) if mark_key.isdigit() else ())
                meta['strokes'] = strokes
                if strokes:
                    meta['notices'] = [
                        notice for notice in meta.get('notices') or []
                        if '文字なしで出力' not in notice]
            rib_gcode = gcode_settings if (
                pc_allowed and (team is None or settings_team == team)
                and (rib_team is None or settings_team == rib_team
                     or team is not None)) else None
            item = meta.get('request_item')
            result = None
            if item is not None and not problem:
                result, trace = _convert_request_item(
                    item, meta, standalone,
                    pc_balsa if pc_allowed else None,
                    pc_dat if pc_allowed else None, effective_balsa)
                if not result.ok:
                    diagnostic = next(
                        (d for d in result.diagnostics
                         if d.code == 'rib_conversion_failed'), None)
                    problem = (diagnostic.message if diagnostic
                               else '変換に失敗しました。')
                    meta.setdefault('code', 'rib_conversion_failed')
                    meta.setdefault('scope', 'rib')
            if trace is not None:
                # One dict backs both the manifest tracking entry
                # and any error record, settled once the row's
                # outcome is known (Issue #101).
                trace = dict(input=str(path), name=rib_name, **trace)
                tracking.append(trace)
            if problem:
                entry = _error(
                    path, problem, rib=rib_name,
                    code=meta.get('code'), scope=meta.get('scope'))
                if meta.get('row') is not None:
                    entry['row'] = meta['row']
                if trace is not None:
                    entry['pipe_hole'] = _finalize_failed_trace(
                        trace, problem)
                errors.append(entry)
                failures.append(dict(
                    input=str(path), name=rib_name,
                    identity=_failure_identity(rib_name, meta),
                    message=str(problem)))
                continue
            try:
                if result is not None:
                    wing = result.wing
                    parts = result.parts
                    data = (result.master if result.master is not None
                            else item.request.master)
                    generated = result.master is not None
                    outputs = list(_encode_parts(
                        wing, parts, meta, payloads=result.dxf))
                else:
                    wing = read_wing(
                        data, effective_balsa,
                        label_strokes=meta.get('strokes'),
                        identity=meta.get('identity'))
                    parts = plan_parts(wing, effective_balsa)
                    outputs = list(_encode_parts(wing, parts, meta, balsa=effective_balsa))
                json.dumps(wing.source, allow_nan=False)
                if notices is not None:
                    notices.extend(meta.get('notices') or [])
                if trace is not None:
                    trace['outcome'] = 'output'
            except (OSError, ValueError, OverflowError, RecursionError) as error:
                entry = _error(path, error, rib=rib_name)
                if trace is not None:
                    entry['pipe_hole'] = _finalize_failed_trace(
                        trace, error)
                errors.append(entry)
                failures.append(dict(
                    input=str(path), name=rib_name,
                    identity=_failure_identity(rib_name, meta),
                    message=str(error)))
                continue

            master_payload = None
            if result is not None:
                master_payload = result.master_dxf
                for diagnostic in result.diagnostics:
                    if diagnostic.code == 'master_dxf_failed':
                        errors.append(_error(
                            path, diagnostic.message, rib=rib_name,
                            stage='マスターDXF'))
            elif generated and dxf_source is not None:
                try:
                    master_payload = encode_from_plan(**dxf_source)
                except ValueError as error:
                    errors.append(_error(path, error, rib=rib_name, stage='マスターDXF'))

            preparation = None
            if rib_gcode and rib_gcode.emit:
                try:
                    cnc = next(part for part in parts if part.kind == 'cnc')
                    preparation = plan_gcode(wing, cnc, rib_gcode, data.get('spar_hole_index'))
                    if preparation['status'] == 'needs_spar_hole':
                        errors.append(_error(path, preparation['message'], rib=rib_name, stage='G-code準備'))
                except ValueError as error:
                    errors.append(_error(path, error, rib=rib_name, stage='G-code準備'))
            yield (path, wing, digest, outputs, preparation,
                   data if generated else None, master_payload, parts,
                   meta)


def _write_verified(stage, relative, payload):
    path = stage / relative
    path.parent.mkdir(exist_ok=True)
    with path.open('xb') as stream:
        stream.write(payload)
    if path.read_bytes() != payload:
        raise OSError(f'保存後の照合に失敗しました。{relative}')
    return _sha256(payload)


def _json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')


_nesting_payload = nesting_payload


def _nesting_holds(groups, failures, nesting_settings):
    """Wing label -> hold reason for nesting (Issue #91).

    A wing's nesting is held when its rib set cannot be trusted:
    the same wing and rib number supplied more than once, a failed
    input belonging to the wing, or a failed input whose wing
    cannot be identified at all (then every wing is held, because
    the failed rib might belong to any of them).  Rib-number gaps
    alone never hold nesting: no required-rib list exists.
    """
    held = {}
    for label, members in groups.items():
        seen = {}
        for path, wing, rib, _parts in members:
            seen.setdefault(rib, []).append((path, wing))
        duplicates = {rib: entries for rib, entries in seen.items()
                      if len(entries) > 1}
        if duplicates:
            detail = '、'.join(
                f"{rib}番が{len(entries)}件"
                f"（{'、'.join(str(path) for path, _ in entries)}）"
                if isinstance(rib, int) else
                f"{rib}が{len(entries)}件"
                f"（{'、'.join(str(path) for path, _ in entries)}）"
                for rib, entries in sorted(
                    duplicates.items(), key=lambda item: str(item[0])))
            held[label] = (
                f'同一翼・同一番号の重複があります: {detail}。',
                '同一翼・同一番号の重複があるため板取りを保留しました。')
    unidentified = [failure for failure in failures
                    if failure['identity'] is None]
    for failure in failures:
        if failure['identity'] is not None \
                and failure['identity'][0] in groups:
            label = failure['identity'][0]
            held.setdefault(
                label,
                (f"入力に失敗したリブがあります: {failure['name']}"
                 f"（{failure['input']}、{failure['message']}）。",
                 '入力に失敗したリブがあるため板取りを保留しました。'))
    if unidentified:
        detail = '、'.join(
            f"{failure['name']}（{failure['input']}）"
            for failure in unidentified)
        for label in groups:
            held.setdefault(
                label,
                (f'翼を識別できない失敗入力があります: {detail}。',
                 '翼を識別できない失敗入力があるため'
                 '板取りを保留しました。'))
    return held


_REASON_LABELS = {
    'interference_avoidance': '単独の干渉回避でyオフセットを変更',
    'unified': '同一CSV内の統一でyオフセットを決定',
    'no_common_solution': '同一CSV内で共通解がなく先頭行の指定値を採用',
    'cross_file_difference': '複数ファイル間で最終yオフセットが異なる',
}


def _pipe_notices(tracking, shared=False, input_index=None):
    """Human-readable pipe-hole notices (Issue #92).

    Only changes and differences are announced; an as-specified
    hole produces no notice.  Only rows that actually output take
    part, in adoption notices and in the cross-file final-value
    comparison alike (Issue #101).
    """
    tracking = [entry for entry in tracking
                if entry.get('outcome') == 'output']
    notices = []
    for entry in tracking:
        reason = entry['reason']
        if reason not in _REASON_LABELS:
            continue
        specified = entry['specified_offset_mm']
        final = entry['final_offset_mm']
        if final is not None and specified == final \
                and reason != 'no_common_solution':
            continue
        if shared:
            where = f"入力{(input_index or {}).get(entry['input'])}"
            if entry['line'] is not None:
                where += f" {entry['line']}行目"
        elif reason == 'no_common_solution' and specified == final:
            # First row: its value was adopted for the whole wing.
            notices.append(
                f'アルミパイプ穴 {entry["name"]}'
                f"（{entry['input']} {entry['line']}行目）: "
                '同一CSV内で共通解がなく、この行の指定値'
                f" Y={specified['y']:.3f} mm を翼全体の採用値としました。")
            continue
        else:
            where = entry['name'] or entry['wing'] or ''
            if entry['line'] is not None:
                where += f"（{entry['input']} {entry['line']}行目）"
            else:
                where += f"（{entry['input']}）"
        if shared and reason == 'no_common_solution' \
                and specified == final:
            notices.append(
                f'アルミパイプ穴 {where}: '
                '同一CSV内で共通解がなく、この行の指定値'
                f" Y={specified['y']:.3f} mm を翼全体の採用値としました。")
            continue
        notices.append(
            f'アルミパイプ穴 {where}: {_REASON_LABELS[reason]}。'
            f"指定 X={specified['x']:.3f} mm、Y={specified['y']:.3f} mm"
            + (f" → 最終 X={final['x']:.3f} mm、Y={final['y']:.3f} mm。"
               if final else ' → 最終値は未確定です。'))
    by_wing = {}
    for entry in tracking:
        if entry['wing'] and entry['final_offset_mm']:
            by_wing.setdefault(entry['wing'], []).append(entry)
    for wing, entries in by_wing.items():
        inputs = {entry['input'] for entry in entries}
        finals = {round(entry['final_offset_mm']['y'], 6)
                  for entry in entries}
        if len(inputs) > 1 and len(finals) > 1:
            if shared:
                detail = '、'.join(
                    f"入力{(input_index or {}).get(entry['input'])}"
                    + (f" {entry['line']}行目" if entry['line'] else '')
                    + f" Y={entry['final_offset_mm']['y']:.3f} mm"
                    for entry in entries)
            else:
                detail = '、'.join(
                    f"{entry['name']}（{entry['input']}"
                    + (f" {entry['line']}行目" if entry['line'] else '')
                    + f"）Y={entry['final_offset_mm']['y']:.3f} mm"
                    for entry in entries)
            notices.append(
                f'アルミパイプ穴 {wing}: '
                f"{_REASON_LABELS['cross_file_difference']}。"
                '統一は同一CSV内のみであり、ファイル間では'
                f'自動変更していません。{detail}。')
    return notices


def export_wings(selections, destination, *, balsa_settings=None, gcode_settings=None,
                 dat_settings=None, nesting_settings=None,
                 label_catalogs=None, settings_team=None,
                 diagnostics_out=None):
    """Batch CSV and JSON masters; publish a new output folder after readback.

    A CSV whose header names the dat parameter columns is a parameter
    CSV: each row generates its master from the referenced dat file,
    and the generated master is saved under 生成マスター in the output
    folder so it can be inspected and reused as a JSON master.
    """
    errors = []
    failures = []
    tracking = []
    adapter_notices = []
    batch_info = {}
    prepared = list(_prepare_wings(
        selections, errors, failures, tracking,
        balsa_settings, gcode_settings, dat_settings,
        adapter_notices, batch_info,
        label_catalogs=label_catalogs, settings_team=settings_team))
    # Team rule: nesting comes from the rule alone; the PC nesting
    # settings of another/unknown team never enable or shape it.
    if batch_info.get('team') is not None:
        nesting_settings = batch_info.get('nesting_settings')
    if not prepared:
        if diagnostics_out is not None:
            diagnostics_out.append(dict(
                errors=errors, notices=adapter_notices))
        return None, [], errors
    notices = _pipe_notices(tracking) + adapter_notices
    input_index = batch_info.get('input_index', {})
    shared_notices = _pipe_notices(
        tracking, shared=True, input_index=input_index)
    for entry in batch_info.get('processing_settings_inputs', []):
        shared_notices.append(
            f"{PROCESSING_KIND_LABELS[entry['kind']]}"
            'を適用しました（GUI／CLI設定より優先）。')
    simplex_issues = [dict(input=failure['input'], name=failure['name'],
                           message=failure['message'])
                      for failure in failures
                      if 'Simplex' in failure['message']
                      or '実測線' in failure['message']]
    # Issue #103: ribs without measured strokes are output label-less;
    # record them as notices, not failures.
    for path, wing, _d, _o, _p, _g, _m, parts, _meta in prepared:
        if not wing.strokes:
            simplex_issues.append(dict(
                input=path.name, name=wing.name, shared=True,
                input_index=input_index.get(str(path)),
                message='文字線の指定がないため文字なしで出力しました。'))
        else:
            for part in parts:
                if getattr(part, 'label_omitted', False):
                    kind = {'balsa': '補強用バルサ',
                            'triangle': '三角バルサ'}.get(part.kind, part.kind)
                    simplex_issues.append(dict(
                        input=path.name, name=wing.name, shared=True,
                        input_index=input_index.get(str(path)),
                        message=f'{kind}に文字が収まらないため'
                                '文字なしで出力しました。'))
    # Shared manifest, built from an allowlist of resolved results
    # only (manifest_format 2): no original settings object, no
    # input names/paths, no rejected-input identity, no raw
    # exception text.  Local detail stays in the returned errors
    # and diagnostics_out.  Readers must use input_index/row/code
    # instead of the former input/message fields.
    manifest = dict(
        manifest_format=2, version=VERSION, units='mm', wings=[],
        errors=[], notices=shared_notices,
        pipe_hole_tracking=[
            shared_tracking(entry, input_index.get(entry['input']))
            for entry in tracking])
    if batch_info.get('team'):
        manifest['team'] = batch_info['team']
    if batch_info.get('processing_settings_input'):
        manifest['processing_settings_input'] = (
            batch_info['processing_settings_input'])
    if batch_info.get('processing_settings_inputs'):
        manifest['processing_settings_inputs'] = (
            batch_info['processing_settings_inputs'])
    if simplex_issues:
        # Only accepted ribs are named; failure-derived entries
        # (rejected inputs) are counted, never identified.
        manifest['simplex_issues'] = [
            dict(input_index=item.get('input_index'),
                 name=item['name'], message=item['message'])
            for item in simplex_issues if item.get('shared')]
        manifest['simplex_issue_count'] = len(simplex_issues)
        notices.append(
            '文字線の不足・不一致が'
            f"{len(simplex_issues)}件あります: "
            + '、'.join(f"{item['name']}（{item['message']}）"
                        for item in simplex_issues))
        shared_notices.append(
            f'文字線の不足・不一致が{len(simplex_issues)}件あります。'
            '文字なしで出力したリブがあります。')
    local_wings = []
    names = {kind: [] for kind in output_policy.OUTPUT_FOLDERS}
    master_names = []
    master_dxf_names = []
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.wing-dxf-', dir=destination.parent) as temporary:
        stage = Path(temporary) / 'output'
        stage.mkdir()
        for (path, wing, digest, outputs, preparation, generated,
                 master_payload, parts, meta) in prepared:
            record = dict(name=wing.name, input=path.name, input_sha256=digest,
                          source=wing.source, outputs=[])
            if wing.identity is not None:
                record['identity'] = dict(
                    team=wing.identity.team, wing_id=wing.identity.wing_id,
                    rib_id=wing.identity.rib_id,
                    display_name=wing.identity.display_name,
                    mark_key=wing.identity.mark_key)
            for part, stem, payload in outputs:
                filename = output_policy.unique_name(stem, names[part.kind])
                names[part.kind].append(filename)
                relative = Path(output_policy.OUTPUT_FOLDERS[part.kind]) / (filename + '.dxf')
                digest_saved = _write_verified(stage, relative, payload)
                record['outputs'].append(dict(
                    kind=part.kind, path=relative.as_posix(), sha256=digest_saved,
                    outline_segments=len(part.outline), round_holes=len(part.holes),
                    other_cutouts=len(part.cutouts), marking_strokes=len(part.marking),
                    thickness_mm=part.thickness_mm))
                if part.kind == 'cnc' and preparation is not None:
                    preparation['cnc_dxf'] = relative.as_posix()
                    preparation_path = Path('G-code準備') / (filename + '.md')
                    # Shared output: the local NC destination is
                    # never recorded, only that one is set.
                    shared_preparation = dict(preparation)
                    if shared_preparation.get('planned_directory'):
                        shared_preparation['planned_directory'] = \
                            '指定あり（ローカル設定）'
                    report = render_gcode_preparation(
                        shared_preparation).encode('utf-8')
                    preparation_digest = _write_verified(stage, preparation_path, report)
                    record['gcode_preparation'] = dict(
                        path=preparation_path.as_posix(), sha256=preparation_digest,
                        status=preparation['status'])
            if generated is not None:
                filename = output_policy.unique_name(wing.name, master_names)
                master_names.append(filename)
                relative = Path('生成マスター') / (filename + '.json')
                if isinstance(generated, dict) and isinstance(
                        generated.get('source'), dict) and \
                        generated['source'].get('dat_file'):
                    generated = dict(generated, source=dict(
                        generated['source'],
                        dat_file=sanitized_source_name(
                            generated['source']['dat_file'])))
                master_digest = _write_verified(stage, relative, _json_bytes(generated))
                record['generated_master'] = dict(
                    path=relative.as_posix(), sha256=master_digest)
            if master_payload is not None:
                filename = output_policy.unique_name(wing.name, master_dxf_names)
                master_dxf_names.append(filename)
                relative = Path('マスターDXF') / (filename + '.dxf')
                master_dxf_digest = _write_verified(stage, relative, master_payload)
                record['master_dxf'] = dict(
                    path=relative.as_posix(), sha256=master_dxf_digest)
            local_wings.append(record)
            manifest['wings'].append(
                shared_wing(record, input_index.get(str(path))))

        # Nesting runs when the batch settings enable it or a
        # processing-settings JSON specifies it for some wing
        # (Issue #105); per-wing effective settings follow the
        # documented priority, explicit null disables that wing.
        nesting_overrides = [
            meta.get('nesting_settings')
            for *_rest, meta in prepared
            if meta and 'nesting_settings' in meta]
        if (nesting_settings is not None and nesting_settings.emit) \
                or any(settings is not None and settings.emit
                       for settings in nesting_overrides):
            manifest['nesting'] = []
            manifest['nesting_held'] = []
            groups = {}
            group_labels = {}
            for (path, wing, _digest, _outputs, _prep, _gen, _payload,
                 parts, meta) in prepared:
                if wing.identity is not None:
                    scope = (f'{wing.identity.team}/'
                             f'{wing.identity.wing_id}')
                    rib_key = wing.identity.rib_id
                    group_labels[scope] = wing.identity.wing_id
                else:
                    identity = wing_identity(wing.name)
                    scope, rib_key = identity[0], identity[1]
                    group_labels[scope] = scope
                groups.setdefault(scope, []).append(
                    (path, wing, rib_key, parts, meta or {}))
            held = _nesting_holds(
                {scope: [(p, w, r, parts)
                         for p, w, r, parts, _m in members]
                 for scope, members in groups.items()},
                failures, nesting_settings)
            nesting_names = []
            for scope, members in groups.items():
                label = group_labels[scope]
                overrides = [meta['nesting_settings']
                             for *_rest, meta in members
                             if 'nesting_settings' in meta]
                if overrides and any(
                        settings != overrides[0]
                        for settings in overrides[1:]):
                    held.setdefault(
                        scope,
                        ('同一翼内で板取りの処理設定が一致しません。',
                         '同一翼内で板取りの処理設定が一致しないため'
                         '板取りを保留しました。'))
                    effective_nesting = overrides[0]
                elif overrides:
                    effective_nesting = overrides[0]
                else:
                    effective_nesting = nesting_settings
                if effective_nesting is None \
                        or not effective_nesting.emit:
                    continue
                if effective_nesting.missing_fields():
                    errors.append(_error(
                        members[0][0],
                        '板取りの処理設定が未指定です。不足項目: '
                        + '、'.join(
                            f'nesting.{name}' for name in
                            effective_nesting.missing_fields())
                        + '。処理設定JSONまたは設定画面で全項目を'
                          '指定してください。',
                        rib=label, stage='板取り'))
                    continue
                planned = dict(
                    balsa=len(members),
                    triangle=len(members)
                    * effective_nesting.triangle_quantity)
                if scope in held:
                    detailed_reason, shared_reason = held[scope]
                    manifest['nesting_held'].append(dict(
                        wing=label, reason=shared_reason,
                        code='nesting_held',
                        members=[wing.name
                                 for _, wing, _, _, _ in members],
                        input_indices=[
                            input_index.get(str(path))
                            for path, _, _, _, _ in members],
                        planned_parts=planned))
                    errors.append(_error(
                        members[0][0],
                        f'{label}の板取りを保留しました。{detailed_reason}'
                        f"予定数量は補強用バルサ{planned['balsa']}個、"
                        f"三角バルサ{planned['triangle']}個です。"
                        '個別DXFは確認用として出力しています。',
                        rib=label, stage='板取り保留'))
                    continue
                for kind, kind_label in (('balsa', '補強用バルサ'),
                                         ('triangle', '三角バルサ')):
                    try:
                        # Reuse the parts planned for the individual
                        # DXFs; nesting never replans geometry.
                        items = [(wing.name, part)
                                 for _, wing, _, parts, _m in members
                                 for part in parts if part.kind == kind]
                        if kind == 'triangle':
                            items = items * effective_nesting.triangle_quantity
                        if not items:
                            continue
                        sheets, info = pack_parts(
                            items, effective_nesting)
                        payload = _nesting_payload(
                            sheets, effective_nesting,
                            members[0][4].get('balsa_settings'))
                        # Wing identity and saved-name collision
                        # avoidance are separate: 左-A番翼 and
                        # 左-a番翼 are distinct wings whose saved
                        # names collide on case-insensitive file
                        # systems, so uniquify the saved name only.
                        stem = output_policy.unique_name(
                            f'{label}-{kind_label}-板取り', nesting_names)
                        nesting_names.append(stem)
                        relative = Path('板取り') / (stem + '.dxf')
                        digest_saved = _write_verified(stage, relative, payload)
                        manifest['nesting'].append(shared_nesting(dict(
                            wing=label, kind=kind, path=relative.as_posix(),
                            saved_name=stem + '.dxf',
                            members=[wing.name
                                     for _, wing, _, _, _ in members],
                            sha256=digest_saved, **info)))
                    except (ValueError, OverflowError) as error:
                        errors.append(_error(members[0][0], error,
                                             rib=label, stage='板取り'))
        manifest['counts'] = dict(
            ribs=len(manifest['wings']),
            part_dxf=sum(len(wing['outputs'])
                         for wing in manifest['wings']),
            master_dxf=sum('master_dxf' in wing
                           for wing in manifest['wings']),
            nesting_dxf=len(manifest.get('nesting', [])),
            gcode_preparations=sum('gcode_preparation' in wing
                                   for wing in manifest['wings']))
        manifest['counts']['total_dxf'] = (
            manifest['counts']['part_dxf']
            + manifest['counts']['master_dxf']
            + manifest['counts']['nesting_dxf'])

        manifest['errors'] = [
            shared_error(entry, input_index.get(entry.get('input')))
            for entry in errors]
        _write_verified(stage, Path('manifest.json'), _json_bytes(manifest))
        try:
            _rename_no_replace(stage, destination)
        except FileExistsError:
            destination = destination.with_name(f'{destination.name}_{uuid.uuid4().hex[:12]}')
            _rename_no_replace(stage, destination)
    if diagnostics_out is not None:
        diagnostics_out.append(dict(errors=errors, notices=notices))
    return destination, local_wings, errors
