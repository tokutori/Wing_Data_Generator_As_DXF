"""Input adapters: files and team rules in, core values out (#104).

Everything format-specific lives here or in the legacy readers that
export.py drives: file enumeration, extension/header/encoding
detection, column mapping, relative-path resolution, unit
interpretation, and each team's identity rules.  Adding a format
means adding an adapter like ``read_team_csv`` below; core.py and
the DXF generation do not change.

The legacy team's rule (rib number parsed from 「○○番翼-番号」) is
confined to ``legacy_identity`` and the existing readers.  It is a
compatibility adapter, not a premise of the common calculation.
"""

import csv
from dataclasses import replace
import io
import re
import unicodedata
from pathlib import Path

from .balsa_settings import BalsaSettings
from .core import Diagnostic, Identity, RibRequest, SourceRef
from .csv_batch import decode_csv_bytes
from .dat_geometry import decode_dat_bytes, parse_dat, read_dat
from .dat_master import DatMasterSettings

# Hypothetical other-team format bundled as a worked example
# (examples/team_b/ribs.csv).  These column names are this adapter's
# contract only; no team is required to adopt them.
TEAM_CSV_COLUMNS = ('WingID', 'Station', 'DisplayName', 'MarkKey',
                    'AirfoilFile', 'Chord_mm', 'SparDiameter_mm')
TEAM_NAME = 'ORBIT'


def legacy_identity(name):
    """(wing label, rib number) from a legacy master name, or None.

    Recognition follows balsa_geometry.parse_rib_number: NFKC,
    exactly one 「番翼-番号」, no decimal/range suffix.  The label
    keeps everything before 番翼, so hyphens and left/right marks
    in the wing name survive (A-左サンプル番翼 and A-右サンプル番翼 stay
    distinct), while a fullwidth hyphen before the number
    normalises away (Issue #91).
    """
    if not isinstance(name, str):
        return None
    normalized = unicodedata.normalize('NFKC', name).strip()
    matches = list(re.finditer(r'番翼\s*-\s*([0-9]+)', normalized))
    if normalized.count('番翼') != 1 or len(matches) != 1 \
            or matches[0].start() <= 0:
        return None
    match = matches[0]
    if re.match(r'\s*(?:[.\-+/,~〜～_]\s*[0-9]|[eE][+-]?[0-9])',
                normalized[match.end():]):
        return None
    label = normalized[:match.start()] + '番翼'
    return label, int(match.group(1))


def is_team_csv(raw):
    """True when the header row names the team-CSV columns.

    The header is the first non-blank row, parsed with the CSV
    reader exactly as conversion parses it, so a leading blank or
    whitespace line cannot hide the format (or its references).
    """
    if not isinstance(raw, (bytes, bytearray)):
        return False
    try:
        text = decode_csv_bytes(bytes(raw))
        rows = csv.reader(io.StringIO(text, newline=''), strict=True)
        for row in rows:
            if not any(cell.strip() for cell in row):
                continue
            columns = {cell.strip() for cell in row}
            return set(TEAM_CSV_COLUMNS) <= columns
    except (UnicodeDecodeError, csv.Error):
        return False
    return False


def parse_team_csv_rows(payload):
    """Format-level parse of a team CSV.

    Returns (header, rows, diagnostic) where rows are
    (original_line, values_by_column) pairs and diagnostic is a
    Diagnostic for a missing-column header or an empty file, else
    None.  This single parse determines the columns, the original
    line numbers and the AirfoilFile references; assignment
    checking and conversion both consume it.  A CSV syntax failure
    raises ValueError: it is never treated as "no references".
    """
    text = decode_csv_bytes(payload)
    reader = csv.reader(io.StringIO(text, newline=''), strict=True)
    header = None
    rows = []
    try:
        for row in reader:
            line = reader.line_num
            if not any(cell.strip() for cell in row):
                continue
            if header is None:
                header = [cell.strip() for cell in row]
                missing = [c for c in TEAM_CSV_COLUMNS
                           if c not in header]
                if missing:
                    return header, rows, Diagnostic(
                        'input_missing_columns', 'input',
                        '必須列がありません: '
                        f'{"、".join(missing)}。'
                        '単位は列名の _mm で示してください。')
                continue
            values = {header[i]: (row[i].strip() if i < len(row)
                                  else '')
                      for i in range(len(header))}
            rows.append((line, values))
    except csv.Error as error:
        raise ValueError(
            f'{reader.line_num}行目付近の引用符または区切りが'
            f'不正です: {error}') from error
    if header is None:
        return None, rows, Diagnostic('input_empty', 'input',
                                      '空のCSVです。')
    return header, rows, None


def _team_number(value, column, line):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(
            f'{line}行目: {column} は数値で指定してください'
            f'（単位は列名の _mm が示します）: {value!r}')
    if number <= 0:
        raise ValueError(f'{line}行目: {column} は正の値で指定してください。')
    return number


class _RowError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def read_team_csv(path, payload, dat_settings=None,
                  balsa_settings=None, *, team=None,
                  assigned_team=None, parsed=None, dat_contents=None):
    """Read the hypothetical team CSV into core RibRequests.

    Returns (requests, diagnostics).  Identity comes only from the
    WingID/Station/MarkKey columns; DisplayName is never parsed.
    A missing unit suffix in the header, a missing required value,
    or an unreadable airfoil file is a per-row diagnostic with a
    code, and that row is skipped without blocking other rows.
    An unknown MarkKey yields label-less output with a notice
    (Issue #103 policy), never a substituted label.
    """
    dat_settings = dat_settings or DatMasterSettings()
    balsa_settings = balsa_settings or BalsaSettings()
    # team is the team rule in force, or None for the legacy
    # no-rule route.  With a rule, every row must carry a matching
    # TeamID or the whole file must be explicitly assigned to that
    # team (assigned_team); identity is never inferred from the
    # selected rule, the file name, or the folder name.
    rule_team = team
    path = Path(path)
    if parsed is None:
        parsed = parse_team_csv_rows(payload)
    header, parsed_rows, parse_diagnostic = parsed
    requests = []
    diagnostics = []
    if parse_diagnostic is not None:
        diagnostics.append(Diagnostic(
            parse_diagnostic.code, parse_diagnostic.scope,
            f'{path.name}: {parse_diagnostic.message}',
            parse_diagnostic.identity, parse_diagnostic.source))
        return requests, diagnostics
    for line, values in parsed_rows:
        wing_id = values['WingID']
        rib_id = values['Station']
        display = values['DisplayName'] or rib_id
        mark_key = values['MarkKey']
        row_team = values.get('TeamID')
        identity_team = rule_team or row_team or assigned_team or TEAM_NAME
        identity = Identity(identity_team, wing_id, rib_id, display,
                            mark_key)
        source = SourceRef(
            path.name, line,
            nesting_scope=f'{identity_team}/{wing_id}')
        try:
            if rule_team is not None:
                if row_team is None or row_team == '':
                    if assigned_team != rule_team:
                        raise _RowError(
                            'input_team_unassigned',
                            f'{line}行目: TeamID がありません。'
                            'チーム用ルール使用時は TeamID 列で所属を'
                            '明示するか、入力一覧JSONでこのファイルを'
                            'ルールのチームへ割り当ててください。')
                elif row_team != rule_team:
                    raise _RowError(
                        'input_team_mismatch',
                        f'{line}行目: TeamID とルールのチームIDが'
                        '一致しません（大文字小文字を区別します）。')
            if not wing_id or not rib_id:
                raise ValueError(
                    f'{line}行目: WingID と Station は必須です。')
            if not values['AirfoilFile']:
                raise ValueError(
                    f'{line}行目: AirfoilFile は必須です。')
            chord_mm = _team_number(values['Chord_mm'], 'Chord_mm', line)
            spar_mm = _team_number(
                values['SparDiameter_mm'], 'SparDiameter_mm', line)
            airfoil_path = path.parent / values['AirfoilFile']
            verified = (dat_contents or {}).get(
                airfoil_path.resolve())
            airfoil = parse_dat(
                decode_dat_bytes(verified) if verified is not None
                else read_dat(airfoil_path))
        except (OSError, UnicodeDecodeError, ValueError) as error:
            diagnostics.append(Diagnostic(
                getattr(error, 'code', 'input_row_invalid'), 'rib',
                str(error), identity, source))
            continue
        strokes = ()
        if mark_key.isdigit():
            strokes = tuple(
                balsa_settings.strokes_for(int(mark_key), 0.))
        if not strokes:
            diagnostics.append(Diagnostic(
                'label_missing', 'rib',
                f'{line}行目: MarkKey {mark_key!r} の文字線がないため'
                '文字なしで出力します。', identity, source))
        design = replace(dat_settings, spar_diameter_mm=spar_mm)
        requests.append(RibRequest(
            identity, source, 'airfoil', airfoil=airfoil,
            design=design, chord_mm=chord_mm,
            label_strokes=strokes,
            explicit_team=row_team or None))
    return requests, diagnostics


# --- Conversion-request JSON and processing-settings JSON (#105) ---
#
# This application is a DXF modifier: shape data (DAT / CSV / JSON)
# and processing settings (secondary structure, nesting, holes,
# labels) are separate inputs.  These JSON kinds express that split:
#
# * ``wing-dxf-conversion-request``: shape references/embedded shape
#   data (``ribs``) plus a separate ``processing`` object.  Swapping
#   only ``processing`` re-applies different processing to the same
#   shapes.
# * ``wing-dxf-processing-settings``: processing settings alone,
#   selected as an independent input next to shape inputs.
# * Three per-process kinds (#107) split the standalone settings by
#   the process they drive: rib generation
#   (``wing-dxf-rib-processing-settings``, ``processing.design``),
#   triangle-balsa generation
#   (``wing-dxf-triangle-balsa-processing-settings``, the
#   ``triangle_*`` balsa fields) and support-balsa generation
#   (``wing-dxf-support-balsa-processing-settings``,
#   ``stringer_offset_mm``).  The common balsa fields
#   (``hole_diameter_mm``, ``plate_thickness_mm``, the balsa
#   colours, ``label_catalog_path``) and ``processing.nesting`` are accepted
#   by all three.  Fields belonging to another process are unknown
#   fields, never applied by guesswork.
#
# Several standalone processing inputs (the unified kind and/or the
# per-process kinds) merge item by item.  An item specified with
# different values by several files is ambiguous: it is diagnosed
# (``input_ambiguous_processing``) and not applied, while the other
# items still apply.  The same value specified twice applies.
#
# Priority (highest first): per-rib design/label in a request,
# standalone processing-settings inputs, processing embedded in a
# request, GUI/CLI settings.  There are no built-in defaults:
# unspecified required items are reported as missing.  See INPUT_SPEC.md.

import math
from dataclasses import asdict, dataclass, fields as _dc_fields

from .core import ExecutionOptions
from .dat_geometry import DatData
from .nesting import NestingSettings

REQUEST_KIND = 'wing-dxf-conversion-request'
PROCESSING_KIND = 'wing-dxf-processing-settings'
RIB_PROCESSING_KIND = 'wing-dxf-rib-processing-settings'
TRIANGLE_BALSA_PROCESSING_KIND = \
    'wing-dxf-triangle-balsa-processing-settings'
SUPPORT_BALSA_PROCESSING_KIND = \
    'wing-dxf-support-balsa-processing-settings'
REQUEST_SCHEMA_VERSION = 1

# Standalone processing-settings kinds and their Japanese labels,
# used in notices and the manifest (#107).
PROCESSING_KIND_LABELS = {
    PROCESSING_KIND: '処理設定JSON',
    RIB_PROCESSING_KIND: 'リブ生成処理設定JSON',
    TRIANGLE_BALSA_PROCESSING_KIND: '三角バルサ生成処理設定JSON',
    SUPPORT_BALSA_PROCESSING_KIND: '補強用バルサ生成処理設定JSON',
}
PROCESSING_KINDS = tuple(PROCESSING_KIND_LABELS)

# Balsa field ownership by process (#107).  The common fields are
# accepted by every per-process kind; the process-specific fields
# only by their own kind.
COMMON_BALSA_FIELDS = ('label_margin_mm', 'hole_diameter_mm', 'plate_thickness_mm',
                       'hole_color_aci', 'label_color_aci', 'label_catalog_path')
TRIANGLE_BALSA_FIELDS = (
    'triangle_offset_mm', 'triangle_rectangle_width_mm',
    'triangle_rectangle_depth_mm', 'triangle_upper_distance_mm',
    'triangle_lower_distance_mm', 'triangle_upper_hole_shift_mm',
    'triangle_hole_margin_mm', 'triangle_min_hole_margin_mm',
    'triangle_shift_reference_mm')
SUPPORT_BALSA_FIELDS = ('stringer_offset_mm', 'support_hole_margin_mm')

# kind -> (allowed processing keys, allowed balsa fields or None
# for all).  The unified kind and conversion-request embedded
# processing accept everything.
_PROCESSING_RULES = {
    PROCESSING_KIND: (('balsa', 'nesting', 'design'), None),
    RIB_PROCESSING_KIND: (('balsa', 'nesting', 'design'),
                          COMMON_BALSA_FIELDS + ('cnc_thickness_mm',)),
    TRIANGLE_BALSA_PROCESSING_KIND: (
        ('balsa', 'nesting'),
        TRIANGLE_BALSA_FIELDS + COMMON_BALSA_FIELDS),
    SUPPORT_BALSA_PROCESSING_KIND: (
        ('balsa', 'nesting'),
        SUPPORT_BALSA_FIELDS + COMMON_BALSA_FIELDS),
}

_ABSENT = object()


class RequestError(ValueError):
    """Schema failure carrying a diagnostic code."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Processing:
    """Processing settings as partial, unresolved values.

    ``balsa``/``design`` are partial field dicts merged over lower
    priority settings at apply time; ``nesting`` is a resolved
    NestingSettings, None for explicit "no nesting", or _ABSENT.
    """

    balsa: dict = None
    nesting: object = _ABSENT
    design: dict = None
    team: str = None


@dataclass(frozen=True)
class RequestItem:
    """One parsed rib: core request plus unresolved processing bits.

    ``request.design``/``label_strokes`` stay None; export resolves
    them once standalone processing settings are known.
    """

    request: RibRequest
    design_partial: dict = None
    label_spec: tuple = ('none', None)  # ('key', k)|('strokes', t)|('none', None)
    processing: Processing = None


def is_conversion_request(data):
    return isinstance(data, dict) and data.get('kind') == REQUEST_KIND


def is_processing_settings(data):
    """True for the unified and per-process processing kinds."""
    return isinstance(data, dict) \
        and data.get('kind') in PROCESSING_KIND_LABELS


def processing_kind(data):
    """The processing-settings kind of a document, or None."""
    if isinstance(data, dict) \
            and data.get('kind') in PROCESSING_KIND_LABELS:
        return data['kind']
    return None


def _check_keys(obj, allowed, where):
    unknown = sorted(set(obj) - set(allowed))
    if unknown:
        raise RequestError(
            'input_unknown_fields',
            f'{where}: 未知の項目があります: {"、".join(unknown)}。')


def _require_obj(value, where):
    if not isinstance(value, dict):
        raise RequestError(
            'input_invalid_value', f'{where}はJSONオブジェクトで指定してください。')
    return value


def _require_str(obj, key, where, *, allow_empty=False):
    value = obj.get(key)
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise RequestError(
            'input_missing_fields',
            f'{where}: {key} は空でない文字列で指定してください。')
    return value


def _opt_str(obj, key, where, default=''):
    value = obj.get(key, default)
    if value is None:
        return None
    if not isinstance(value, str):
        raise RequestError(
            'input_invalid_value', f'{where}: {key} は文字列で指定してください。')
    return value


def _finite_number(value, where):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise RequestError(
            'input_invalid_value', f'{where}は有限の数で指定してください。')
    return float(value)


def _partial_fields(obj, cls, where, allowed=None):
    """Validate a partial settings object against a dataclass.

    ``allowed`` restricts the accepted field names (per-process
    kinds, #107); anything else is an unknown field.
    """
    if obj is None:
        return None
    _require_obj(obj, where)
    names = {item.name for item in _dc_fields(cls)}
    if allowed is not None:
        names &= set(allowed)
    _check_keys(obj, names, where)
    try:
        cls(**{**asdict(cls()), **obj})
    except (TypeError, ValueError) as error:
        raise RequestError(
            'input_invalid_value', f'{where}: {error}') from error
    return dict(obj)


def parse_processing(obj, where='processing', kind=PROCESSING_KIND):
    """Parse a processing object (or None) into Processing.

    ``kind`` selects the field ownership rules (#107): the unified
    kind (and conversion-request embedded processing) accepts
    ``balsa``/``nesting``/``design`` in full; each per-process kind
    accepts only its own fields plus the common ones.  Anything
    else is an unknown field, never applied by guesswork.
    """
    if obj is None:
        return None
    if kind not in _PROCESSING_RULES:
        raise RequestError(
            'input_schema_unsupported',
            f'{where}: kind {kind!r} には対応していません。')
    allowed_keys, allowed_balsa = _PROCESSING_RULES[kind]
    _require_obj(obj, where)
    _check_keys(obj, allowed_keys, where)
    nesting = _ABSENT
    if 'nesting' in obj:
        if obj['nesting'] is None:
            nesting = None
        else:
            try:
                nesting = NestingSettings.from_dict(obj['nesting'])
            except ValueError as error:
                raise RequestError(
                    'input_invalid_value',
                    f'{where}.nesting: {error}') from error
    balsa = _partial_fields(obj.get('balsa'), BalsaSettings,
                            f'{where}.balsa', allowed_balsa)
    if balsa and balsa.get('label_catalog_path'):
        # A local label catalog is registered per team on this PC
        # only.  No JSON input (team rule, standalone processing,
        # or conversion-request embedded processing) may point at
        # one; that would bypass the per-team registration.
        raise RequestError(
            'input_label_catalog_path_forbidden',
            f'{where}.balsa.label_catalog_path はJSON入力では'
            '指定できません。文字カタログはこのPCでチームIDに'
            '紐付けて登録してください。')
    return Processing(
        balsa=balsa,
        nesting=nesting,
        design=_partial_fields(obj.get('design'), DatMasterSettings,
                               f'{where}.design'))


def _check_header(data, kind, where):
    if not isinstance(data, dict) or data.get('kind') != kind:
        raise RequestError(
            'input_schema_unsupported',
            f'{where}: kind は {kind!r} で指定してください。')
    version = data.get('schema_version')
    if type(version) is not int or version != REQUEST_SCHEMA_VERSION:
        raise RequestError(
            'input_schema_unsupported',
            f'{where}: schema_version {version!r} には対応していません'
            f'（対応版は {REQUEST_SCHEMA_VERSION}）。')


def parse_processing_settings(data, where=None):
    """Parse a standalone processing-settings JSON document.

    Accepts the unified kind and the three per-process kinds
    (#107); the kind in the document selects the field rules.
    """
    kind = processing_kind(data)
    if kind is None:
        raise RequestError(
            'input_schema_unsupported',
            f'{where or "処理設定JSON"}: kind は '
            + '、'.join(repr(name) for name in PROCESSING_KINDS)
            + ' のいずれかで指定してください。')
    where = where or PROCESSING_KIND_LABELS[kind]
    _check_header(data, kind, where)
    _check_keys(data, ('kind', 'schema_version', 'processing', 'team'), where)
    if 'processing' not in data:
        raise RequestError(
            'input_missing_fields', f'{where}: processing が必要です。')
    result = parse_processing(data['processing'], kind=kind)
    if 'team' not in data:
        return result
    team = _require_str(data, 'team', where).strip()
    if kind != PROCESSING_KIND or not result or not isinstance(result.nesting, NestingSettings):
        raise RequestError('input_missing_fields', 'チーム用には板取り設定を含む統合JSONが必要です。')
    try:
        balsa = BalsaSettings(**(result.balsa or {})).require_complete()
        if balsa.label_catalog_path:
            raise ValueError('共有用JSONでは個人の文字カタログのパスを使えません。')
        design = DatMasterSettings(**(result.design or {})).require_complete()
        result.nesting.require_complete()
    except ValueError as error:
        raise RequestError('input_invalid_value', str(error)) from error
    # A shared rule never supplies or clears a private local catalog.
    dimensions = asdict(balsa)
    dimensions.pop('label_catalog_path')
    return replace(result, team=team, balsa=dimensions, design=asdict(design))


def merge_processing_inputs(entries):
    """Merge standalone processing inputs item by item (#107).

    ``entries`` is a list of ``(name, kind, Processing)``.  Returns
    ``(merged, diagnostics)`` where diagnostics is a list of
    ``(code, message)``.  An item (``balsa.<field>``,
    ``design.<field>`` or ``nesting`` as a whole) specified with
    different values by several files is ambiguous: it is
    diagnosed and dropped, so lower-priority settings decide it,
    while every other item still applies.  The same value
    specified by several files applies once.
    """
    if not entries:
        return None, []
    if len(entries) == 1:
        return entries[0][2], []
    diagnostics = []
    merged = {}
    for section in ('balsa', 'design'):
        values = {}
        sources = {}
        conflicted = set()
        for name, _kind, processing in entries:
            partial = getattr(processing, section) or {}
            for field, value in partial.items():
                if field in conflicted:
                    continue
                if field in values and values[field] != value:
                    diagnostics.append((
                        'input_ambiguous_processing',
                        f'処理設定の項目 {section}.{field} が複数の'
                        f'ファイルで異なる値に指定されています: '
                        f'{sources[field]}={values[field]!r}、'
                        f'{name}={value!r}。この項目は適用しません。'))
                    conflicted.add(field)
                    del values[field]
                else:
                    values[field] = value
                    sources[field] = name
        merged[section] = values or None
    nesting = _ABSENT
    nesting_source = None
    nesting_conflicted = False
    for name, _kind, processing in entries:
        if processing.nesting is _ABSENT or nesting_conflicted:
            continue
        if nesting is _ABSENT:
            nesting = processing.nesting
            nesting_source = name
        elif nesting != processing.nesting:
            diagnostics.append((
                'input_ambiguous_processing',
                '処理設定の項目 nesting が複数のファイルで異なる値に'
                f'指定されています: {nesting_source}、{name}。'
                'この項目は適用しません。'))
            nesting = _ABSENT
            nesting_conflicted = True
    return Processing(balsa=merged['balsa'], nesting=nesting,
                      design=merged['design']), diagnostics


def merge_balsa(base, *partials):
    values = asdict(base or BalsaSettings())
    for partial in partials:
        if partial:
            values.update({k: v for k, v in partial.items()
                           if k != 'label_catalog_path'})
    return BalsaSettings(**values)


def merge_design(base, *partials):
    values = asdict(base or DatMasterSettings())
    for partial in partials:
        if partial:
            values.update(partial)
    return DatMasterSettings(**values)


def _parse_identity(obj, where):
    _require_obj(obj, where)
    _check_keys(obj, ('team', 'wing_id', 'rib_id', 'display_name',
                      'mark_key', 'output_name'), where)
    return Identity(
        _require_str(obj, 'team', where),
        _require_str(obj, 'wing_id', where),
        _require_str(obj, 'rib_id', where),
        _require_str(obj, 'display_name', where),
        _opt_str(obj, 'mark_key', where) or '',
        _opt_str(obj, 'output_name', where) or '')


def _parse_source(obj, where, identity, input_id, row):
    if obj is None:
        obj = {}
    _require_obj(obj, where)
    _check_keys(obj, ('input_id', 'row', 'unify_scope',
                      'nesting_scope'), where)
    row_value = obj.get('row', row)
    if row_value is not None and type(row_value) is not int:
        raise RequestError(
            'input_invalid_value', f'{where}: row は整数で指定してください。')
    return SourceRef(
        _opt_str(obj, 'input_id', where) or input_id,
        row_value,
        _opt_str(obj, 'unify_scope', where, None),
        _opt_str(obj, 'nesting_scope', where, None)
        or f'{identity.team}/{identity.wing_id}')


def _parse_label(obj, where, identity):
    if obj is None:
        if identity.mark_key:
            return ('key', identity.mark_key)
        return ('none', None)
    _require_obj(obj, where)
    _check_keys(obj, ('key', 'strokes_cm', 'none'), where)
    specified = [key for key in ('key', 'strokes_cm', 'none')
                 if key in obj]
    if len(specified) != 1:
        raise RequestError(
            'input_invalid_value',
            f'{where}: key / strokes_cm / none のいずれか1つを指定してください。')
    if 'key' in obj:
        return ('key', _require_str(obj, 'key', where))
    if 'none' in obj:
        if obj['none'] is not True:
            raise RequestError(
                'input_invalid_value', f'{where}: none は true で指定してください。')
        return ('none', None)
    raw = obj['strokes_cm']
    if not isinstance(raw, list) or not raw:
        raise RequestError(
            'input_invalid_value',
            f'{where}: strokes_cm は空でない配列で指定してください（単位cm）。')
    strokes = []
    for line in raw:
        if not isinstance(line, list) or len(line) != 2:
            raise RequestError(
                'input_invalid_value',
                f'{where}: strokes_cm の各線には両端の座標が必要です。')
        ends = []
        for point in line:
            if not isinstance(point, list) or len(point) != 3:
                raise RequestError(
                    'input_invalid_value',
                    f'{where}: 文字線の端点は [x, y, 0]（cm）で指定してください。')
            coords = tuple(_finite_number(v, f'{where}: 文字線の端点')
                           for v in point)
            if coords[2] != 0.:
                raise RequestError(
                    'input_invalid_value',
                    f'{where}: 文字線の端点がXY平面上にありません。')
            ends.append(coords)
        if math.dist(ends[0], ends[1]) <= 0.:
            raise RequestError(
                'input_invalid_value', f'{where}: 文字線に長さがない線があります。')
        strokes.append(tuple(ends))
    return ('strokes', tuple(strokes))


def _parse_airfoil(obj, where):
    _require_obj(obj, where)
    _check_keys(obj, ('name', 'units', 'points'), where)
    if obj.get('units') != 'chord':
        raise RequestError(
            'input_invalid_value',
            f'{where}: units は "chord"（翼弦長で正規化した座標）'
            'で明示してください。')
    raw = obj.get('points')
    if not isinstance(raw, list) or len(raw) < 2:
        raise RequestError(
            'input_missing_fields',
            f'{where}: points は2点以上の座標配列で指定してください。')
    points = []
    dimensions = None
    for point in raw:
        if not isinstance(point, list) or len(point) not in (2, 3):
            raise RequestError(
                'input_invalid_value',
                f'{where}: points の各点は [x, y] または [x, y, z] で'
                '指定してください。')
        if dimensions is None:
            dimensions = len(point)
        elif len(point) != dimensions:
            raise RequestError(
                'input_invalid_value',
                f'{where}: points に2列と3列が混在しています。')
        coords = tuple(_finite_number(v, f'{where}: points')
                       for v in point)
        points.append(coords if dimensions == 3 else coords + (0.0,))
    name = _opt_str(obj, 'name', where) or ''
    return DatData(name, dimensions, tuple(points),
                   tuple(range(1, len(points) + 1)))


def _parse_rib(obj, where, input_id, row, processing):
    _require_obj(obj, where)
    _check_keys(obj, ('identity', 'source', 'kind', 'master',
                      'airfoil', 'chord_mm', 'design',
                      'stringer_surfaces', 'rib_number', 'label'),
                where)
    if 'identity' not in obj:
        raise RequestError(
            'input_missing_fields', f'{where}: identity が必要です。')
    identity = _parse_identity(obj['identity'], f'{where}.identity')
    source = _parse_source(obj.get('source'), f'{where}.source',
                           identity, input_id, row)
    kind = obj.get('kind')
    if kind not in ('airfoil', 'master'):
        raise RequestError(
            'input_invalid_value',
            f'{where}: kind は "airfoil" または "master" で指定してください。')
    label_spec = _parse_label(obj.get('label'), f'{where}.label',
                              identity)
    rib_number = obj.get('rib_number')
    if rib_number is not None and (type(rib_number) is not int
                                   or rib_number < 1):
        raise RequestError(
            'input_invalid_value',
            f'{where}: rib_number は1以上の整数で指定してください。')
    surfaces = obj.get('stringer_surfaces',
                       ['lower', 'both', 'upper'])
    if not isinstance(surfaces, list) or any(
            value not in ('upper', 'lower', 'both')
            for value in surfaces):
        raise RequestError(
            'input_invalid_value',
            f'{where}: stringer_surfaces は upper / lower / both の'
            '配列で指定してください。')
    if kind == 'airfoil':
        if 'master' in obj:
            raise RequestError(
                'input_invalid_value',
                f'{where}: airfoil と master は同時に指定できません。')
        if 'airfoil' not in obj or 'chord_mm' not in obj:
            raise RequestError(
                'input_missing_fields',
                f'{where}: airfoil と chord_mm が必要です。')
        chord_mm = _finite_number(obj['chord_mm'],
                                  f'{where}: chord_mm')
        if chord_mm <= 0:
            raise RequestError(
                'input_invalid_value',
                f'{where}: chord_mm は正の値で指定してください。')
        request = RibRequest(
            identity, source, 'airfoil',
            airfoil=_parse_airfoil(obj['airfoil'],
                                   f'{where}.airfoil'),
            chord_mm=chord_mm, rib_number=rib_number,
            stringer_surfaces=tuple(surfaces),
            explicit_team=identity.team)
        design_partial = _partial_fields(
            obj.get('design'), DatMasterSettings, f'{where}.design')
    else:
        if 'airfoil' in obj or 'chord_mm' in obj or 'design' in obj:
            raise RequestError(
                'input_invalid_value',
                f'{where}: master には airfoil / chord_mm / design を'
                '指定できません。')
        if 'master' not in obj:
            raise RequestError(
                'input_missing_fields', f'{where}: master が必要です。')
        master = _require_obj(obj['master'], f'{where}.master')
        request = RibRequest(
            identity, source, 'master', master=master,
            rib_number=rib_number,
            stringer_surfaces=tuple(surfaces),
            explicit_team=identity.team)
        design_partial = None
    return RequestItem(request, design_partial, label_spec, processing)


def parse_conversion_request(data, input_id='conversion-request.json'):
    """Parse a conversion-request JSON document.

    Returns (items, diagnostics, processing).  Top-level schema
    failures raise RequestError; per-rib failures become coded
    diagnostics and that rib is skipped.  Identity is never
    inferred from the display name.
    """
    _check_header(data, REQUEST_KIND, '変換要求JSON')
    _check_keys(data, ('kind', 'schema_version', 'processing',
                       'ribs'), '変換要求JSON')
    processing = parse_processing(data.get('processing'))
    ribs = data.get('ribs')
    if not isinstance(ribs, list) or not ribs:
        raise RequestError(
            'input_missing_fields',
            '変換要求JSON: ribs は空でない配列で指定してください。')
    items = []
    diagnostics = []
    for index, obj in enumerate(ribs):
        where = f'ribs[{index}]'
        try:
            items.append(_parse_rib(obj, where, input_id,
                                    index + 1, processing))
        except RequestError as error:
            identity = None
            if isinstance(obj, dict) \
                    and isinstance(obj.get('identity'), dict):
                raw = obj['identity']
                if all(isinstance(raw.get(key), str)
                       for key in ('team', 'wing_id', 'rib_id',
                                   'display_name')):
                    identity = Identity(
                        raw['team'], raw['wing_id'], raw['rib_id'],
                        raw['display_name'],
                        raw.get('mark_key') or '',
                        raw.get('output_name') or '')
            diagnostics.append(Diagnostic(
                error.code, 'rib', f'{where}: {error}',
                identity,
                SourceRef(input_id, index + 1,
                          nesting_scope=(
                              f'{identity.team}/{identity.wing_id}'
                              if identity else None))))
    return items, diagnostics, processing


ASSIGNMENT_KIND = 'wing-dxf-input-assignments'


def is_input_assignments(data):
    return isinstance(data, dict) and data.get('kind') == ASSIGNMENT_KIND


def parse_input_assignments(data, base_dir, where='入力一覧JSON'):
    """Parse a local input-assignment document.

    Returns ``(team, entries)`` where entries maps each resolved
    file path to its expected SHA-256 hex digest.  This is how an
    input format that cannot carry a team ID (DAT, legacy CSV/JSON)
    is explicitly assigned to one team: relative path plus content
    hash, so editing the file invalidates the assignment.  Paths
    must stay inside the assignment file's folder tree.
    """
    _check_header(data, ASSIGNMENT_KIND, where)
    _check_keys(data, ('kind', 'schema_version', 'team', 'files'), where)
    team = _require_str(data, 'team', where).strip()
    files = data.get('files')
    if not isinstance(files, list) or not files:
        raise RequestError(
            'input_missing_fields',
            f'{where}: files は空でない配列で指定してください。')
    base = Path(base_dir).resolve()
    entries = {}
    for index, item in enumerate(files):
        item_where = f'{where}.files[{index}]'
        _require_obj(item, item_where)
        _check_keys(item, ('path', 'sha256'), item_where)
        relative = _require_str(item, 'path', item_where)
        digest = _require_str(item, 'sha256', item_where).strip().lower()
        if len(digest) != 64 or any(
                c not in '0123456789abcdef' for c in digest):
            raise RequestError(
                'input_invalid_value',
                f'{item_where}: sha256 は64桁の16進数で指定してください。')
        candidate = Path(relative)
        if candidate.is_absolute() or '\\' in relative \
                or re.match(r'^[A-Za-z]:', relative):
            raise RequestError(
                'input_invalid_value',
                f'{item_where}: path は入力一覧JSONからの相対パスで'
                '指定してください。')
        resolved = (base / candidate).resolve()
        if base not in resolved.parents and resolved != base:
            raise RequestError(
                'input_invalid_value',
                f'{item_where}: path は入力一覧JSONのフォルダ配下を'
                '指定してください。')
        if resolved in entries and entries[resolved] != digest:
            raise RequestError(
                'input_assignment_stale',
                f'{item_where}: 同じファイルに異なるハッシュが'
                '指定されています。')
        entries[resolved] = digest
    return team, entries


def processing_to_json(processing):
    """Serialise Processing / ExecutionOptions to a JSON object."""
    if processing is None:
        return None
    if isinstance(processing, ExecutionOptions):
        return dict(
            balsa=asdict(processing.balsa),
            nesting=(asdict(processing.nesting)
                     if processing.nesting is not None else None))
    result = {}
    if processing.balsa is not None:
        result['balsa'] = dict(processing.balsa)
    if processing.nesting is not _ABSENT:
        result['nesting'] = (asdict(processing.nesting)
                             if processing.nesting is not None
                             else None)
    if processing.design is not None:
        result['design'] = dict(processing.design)
    return result


def dump_processing_settings(processing, kind=PROCESSING_KIND):
    """Standalone processing-settings JSON document as a dict.

    ``kind`` may be a per-process kind (#107); the processing must
    then carry only that process's fields plus the common ones,
    exactly as parsing requires, so the document round-trips.
    """
    if kind not in _PROCESSING_RULES:
        raise RequestError(
            'input_schema_unsupported',
            f'kind {kind!r} には対応していません。')
    document = processing_to_json(processing) or {}
    # Re-parse under the kind's rules so a document that would be
    # rejected on input is never written.
    parse_processing(document, kind=kind)
    data = dict(kind=kind, schema_version=REQUEST_SCHEMA_VERSION,
                processing=document)
    if getattr(processing, 'team', None) is not None:
        data['team'] = processing.team
        parse_processing_settings(data)
    return data


def _request_to_json(request):
    identity = request.identity
    source = request.source
    rib = dict(
        identity=dict(team=identity.team, wing_id=identity.wing_id,
                      rib_id=identity.rib_id,
                      display_name=identity.display_name,
                      mark_key=identity.mark_key,
                      output_name=identity.output_name),
        source=dict(input_id=source.input_id, row=source.row,
                    unify_scope=source.unify_scope,
                    nesting_scope=source.nesting_scope),
        kind=request.kind)
    if request.stringer_surfaces is not None:
        rib['stringer_surfaces'] = list(request.stringer_surfaces)
    if request.rib_number is not None:
        rib['rib_number'] = request.rib_number
    if request.label_strokes is not None:
        rib['label'] = (
            dict(strokes_cm=[[list(a), list(b)]
                             for a, b in request.label_strokes])
            if request.label_strokes else dict(none=True))
    elif identity.mark_key:
        rib['label'] = dict(key=identity.mark_key)
    if request.kind == 'airfoil':
        airfoil = request.airfoil
        if isinstance(airfoil, DatData):
            name, points = airfoil.name, airfoil.points
        else:
            name, points = '', airfoil
        rib['airfoil'] = dict(
            name=name, units='chord',
            points=[list(point[:2]) if len(point) < 3
                    or point[2] == 0. else list(point)
                    for point in points])
        rib['chord_mm'] = request.chord_mm
        if request.design is not None:
            rib['design'] = asdict(request.design)
    else:
        rib['master'] = request.master
    return rib


def dump_conversion_request(requests, processing=None):
    """Conversion-request JSON document (dict) from core requests.

    Shape data and processing stay in separate objects, so the
    processing half can be swapped without touching the shapes.
    """
    document = dict(kind=REQUEST_KIND,
                    schema_version=REQUEST_SCHEMA_VERSION,
                    ribs=[_request_to_json(request)
                          for request in requests])
    if processing is not None:
        document['processing'] = processing_to_json(processing)
    return document
