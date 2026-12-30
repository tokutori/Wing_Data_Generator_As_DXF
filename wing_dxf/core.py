"""Common conversion core, separated from every input format (Issue #104).

Design principles (also stated in README.md):

1. Adding an input format must only require a new input adapter (or
   adapter settings); the common calculation and DXF generation here
   do not change, and no team has to rename its wings into another
   team's naming rule.
2. The common conversion runs on in-memory values only: no GUI, no
   input files, no user settings or bundled samples are read.  The
   same design data and effective conditions always produce the same
   part shapes and DXF bytes, regardless of input source or working
   directory.

Adapters (see adapters.py) resolve files, encodings, column names,
relative paths, units and team rules, and hand this module plain
values: identity, source grouping, shape or airfoil points with
resolved design conditions, verified label strokes, and execution
conditions.  Sketch recognition and airfoil-to-master generation are
common calculation and live here (via geometry / dat_port); reading
a DAT file does not.
"""

from dataclasses import dataclass, field
import hashlib

from ._geom import single_dxf_frames, single_dxf_io

from .balsa_settings import BalsaSettings
from .dat_geometry import DatData
from .dat_master import DatMasterSettings
from .dat_port import master_from_plan, plan_from_settings
from .geometry import Part, Wing, plan_parts, read_wing
from .master_dxf import encode_from_plan
from .nesting import NestingSettings, pack_parts, translate_part


@dataclass(frozen=True)
class Identity:
    """Who a rib is, independent of any file or display name.

    ``team``/``wing_id``/``rib_id`` decide grouping (nesting, pipe
    unification scope is carried separately in SourceRef);
    ``display_name`` is only shown; ``mark_key`` selects label
    strokes in the adapter; ``output_name`` seeds saved file names.
    Distinct teams or left/right wings never merge by name.
    """

    team: str
    wing_id: str
    rib_id: str
    display_name: str
    mark_key: str = ''
    output_name: str = ''

    def __post_init__(self):
        if not self.output_name:
            object.__setattr__(self, 'output_name', self.display_name)


@dataclass(frozen=True)
class SourceRef:
    """Where a request came from, as resolved by the adapter.

    ``input_id`` identifies the originating input (not a path the
    core interprets), ``row`` the row within it, ``unify_scope`` the
    group inside which pipe-hole Y unification applies (None = no
    unification), and ``nesting_scope`` the sheet-nesting group.
    """

    input_id: str
    row: int = None
    unify_scope: str = None
    nesting_scope: str = None


@dataclass(frozen=True)
class Diagnostic:
    """Structured failure/notice: code and scope, not message text."""

    code: str
    scope: str  # 'input' | 'rib' | 'wing' | 'batch' | 'output'
    message: str
    identity: Identity = None
    source: SourceRef = None


@dataclass(frozen=True)
class RibRequest:
    """One rib to convert, as in-memory values only.

    ``kind`` is 'master' (``master`` dict, confirmed shape or sketch
    record) or 'airfoil' (``airfoil`` DatData/points plus resolved
    ``design`` DatMasterSettings and ``chord_mm``).
    ``label_strokes`` are verified strokes resolved by the adapter
    (empty tuple = label-less); None keeps the legacy behaviour of
    deriving strokes from ``rib_number`` via the settings catalog.
    """

    identity: Identity
    source: SourceRef
    kind: str
    master: dict = None
    airfoil: object = None
    design: DatMasterSettings = None
    chord_mm: float = None
    rib_number: int = None
    label_strokes: tuple = None
    stringer_surfaces: tuple = None
    # Team ID stated by the input itself (TeamID column /
    # identity.team), or None when the input carries none.  The
    # identity team may fall back to a rule/assignment/legacy
    # name; explicit_team never does.
    explicit_team: str = None


@dataclass(frozen=True)
class ExecutionOptions:
    """Resolved execution conditions; no paths or screen state."""

    balsa: BalsaSettings = None
    nesting: NestingSettings = None


@dataclass
class RibResult:
    identity: Identity
    source: SourceRef
    wing: Wing = None
    parts: tuple = ()
    dxf: dict = field(default_factory=dict)  # kind -> bytes
    master: dict = None        # generated master (airfoil kind)
    plan: object = None        # drawing plan (airfoil kind)
    master_dxf: bytes = None
    diagnostics: list = field(default_factory=list)

    @property
    def ok(self):
        return self.wing is not None


# --- DXF encoding (pure: Part -> bytes, with read-back check) ---

# Issue #108 / WingDXF Issue #1: holes in the two balsa parts carry
# an explicit entity colour (group code 62, AutoCAD Color Index)
# and the label strokes on the TEXT layer carry another, so holes
# and label are visually distinct.  Both colours come from the
# processing settings (balsa.hole_color_aci / balsa.label_color_aci);
# there are no built-in defaults.  Layer names are unchanged, and
# the CNC rib and master DXF carry no entity colour.
_COLOURED_KINDS = frozenset(('balsa', 'triangle'))


def _millimetres(point):
    return [value * 10 for value in point]


def _line(start, end, layer):
    return dict(type='LINE', layer=layer,
                start=_millimetres(start), end=_millimetres(end))


def records_for(part, balsa=None):
    records = []
    for loop in (part.outline, *part.cutouts):
        records.extend(_line(start, end, 'OUTLINE')
                       for start, end in zip(loop, loop[1:] + loop[:1]))
    for hole in part.holes:
        record = dict(type='CIRCLE', layer='OUTLINE',
                      center=_millimetres(hole['center']),
                      radius=hole['radius_cm'] * 10)
        if part.kind in _COLOURED_KINDS:
            record['color'] = (balsa or BalsaSettings()).require_complete().hole_color_aci
        records.append(record)
    for a, b in part.marking:
        record = _line(a, b, 'TEXT')
        if part.kind in _COLOURED_KINDS:
            record['color'] = (balsa or BalsaSettings()).require_complete().label_color_aci
        records.append(record)
    return records


def read_entities(payload):
    """Read every model-space entity and verify millimetre units."""
    pairs = single_dxf_frames._pairs(payload)
    position, end = single_dxf_frames._sections(pairs)
    records = []
    while position < end:
        if pairs[position][0] != 0:
            raise ValueError('DXFの図形開始が不正です。')
        start = position
        position += 1
        while position < end and pairs[position][0] != 0:
            position += 1
        record = single_dxf_frames._entity(
            pairs, start, position, 0.)['record']
        colours = [value for code, value, *_ in pairs[start:position]
                   if code == 62]
        if len(colours) > 1:
            raise ValueError('DXF図形に色指定が複数あります。')
        if colours:
            try:
                record['color'] = int(colours[0])
            except ValueError as error:
                raise ValueError('DXF図形の色指定が不正です。') from error
        records.append(record)
    return records


def _encode_records(records):
    """Encode records, adding group code 62 where a record has colour.

    The shared writer (_geom.single_dxf_io) knows no entity colour,
    so colourless records go through it unchanged and the colour
    pairs are inserted into the ENTITIES section here, in record
    order, immediately after each coloured entity's layer pair.
    """
    plain = [{key: value for key, value in record.items()
              if key != 'color'} for record in records]
    payload = single_dxf_io._dxf(plain)
    colours = [record.get('color') for record in records]
    if all(colour is None for colour in colours):
        return payload
    lines = payload.decode('ascii').split('\n')
    # lines alternate group code / value; the payload ends with a
    # trailing newline, so the final element is empty.
    pairs = [(lines[index], lines[index + 1])
             for index in range(0, len(lines) - 1, 2)]
    output = []
    entity_index = -1
    in_entities = False
    pending_section = False
    pending_colour = None
    for code, value in pairs:
        output.append((code, value))
        if code == '0' and value == 'SECTION':
            pending_section = True
            continue
        if code == '2' and pending_section:
            in_entities = value == 'ENTITIES'
            pending_section = False
            continue
        pending_section = False
        if not in_entities:
            continue
        if code == '0':
            if value == 'ENDSEC':
                in_entities = False
            else:
                entity_index += 1
                pending_colour = colours[entity_index]
        elif code == '8' and pending_colour is not None:
            output.append(('62', str(pending_colour)))
            pending_colour = None
    if entity_index + 1 != len(records) or pending_colour is not None:
        raise ValueError('DXFへの色付けで図形数が一致しません。')
    return ''.join(f'{code}\n{value}\n'
                   for code, value in output).encode('ascii')


def encode_part(part, balsa=None):
    records = records_for(part, balsa)
    payload = _encode_records(records)
    if read_entities(payload) != records:
        raise ValueError('DXFの読戻しで輪郭・穴・文字の定義が一致しません。')
    return payload


def nesting_payload(sheets, settings, balsa=None):
    """Assemble one wing/kind nesting DXF from packed sheets."""
    board_w = settings.board_width_mm / 10
    board_l = settings.board_length_mm / 10
    records = []
    for index, sheet in enumerate(sheets):
        origin_x = index * (board_w + 1.0)
        corners = [(origin_x * 10, 0.0),
                   ((origin_x + board_w) * 10, 0.0),
                   ((origin_x + board_w) * 10, board_l * 10),
                   (origin_x * 10, board_l * 10)]
        records.extend(
            dict(type='LINE', layer='SHEET',
                 start=[*corners[i], 0.0],
                 end=[*corners[(i + 1) % 4], 0.0])
            for i in range(4))
        for _, part in sheet:
            records.extend(records_for(translate_part(part, origin_x, 0.0), balsa))
    payload = _encode_records(records)
    if read_entities(payload) != records:
        raise ValueError('板取りDXFの読戻しで図形の定義が一致しません。')
    return payload


# --- Conversion ---

def _airfoil_data(request):
    airfoil = request.airfoil
    if isinstance(airfoil, DatData):
        return airfoil
    points = tuple(tuple(float(v) for v in point) for point in airfoil)
    dimensions = len(points[0]) if points else 2
    return DatData(request.identity.display_name, dimensions, points,
                   tuple(range(1, len(points) + 1)))


def convert_rib(request, options=None):
    """Convert one rib request; failures become diagnostics."""
    options = options or ExecutionOptions()
    result = RibResult(request.identity, request.source)
    try:
        (options.balsa or BalsaSettings()).require_complete()
        if request.kind == 'airfoil':
            design = (request.design or DatMasterSettings()).require_complete()
            if request.chord_mm is None:
                raise ValueError(
                    '形状入力が未指定です。不足項目: chord_mm。')
            plan = plan_from_settings(
                _airfoil_data(request), request.chord_mm / 10., design)
            result.plan = plan
            pipe_mm = (design.pipe_diameter_mm
                       if design.pipe_enabled else None)
            result.master = master_from_plan(
                request.identity.display_name, plan,
                spar_diameter_mm=design.spar_diameter_mm,
                stringer_surfaces=(request.stringer_surfaces or (
                    (design.stringer1_surface, design.stringer2_surface,
                     design.stringer3_surface)
                    if design.stringer_enabled else ())),
                trailing_distance_mm=design.trailing_distance_mm,
                dat_name=request.source.input_id,
                chord_mm=request.chord_mm,
                pipe_diameter_mm=pipe_mm)
            try:
                result.master_dxf = encode_from_plan(
                    plan=plan, spar_diameter_mm=design.spar_diameter_mm,
                    pipe_diameter_mm=pipe_mm)
            except ValueError as error:
                result.diagnostics.append(Diagnostic(
                    'master_dxf_failed', 'rib', str(error),
                    request.identity, request.source))
            master = result.master
        elif request.kind == 'master':
            master = request.master
        else:
            raise ValueError(f'未知の入力種別です: {request.kind!r}')
        result.wing = read_wing(
            master, options.balsa, rib_number=request.rib_number,
            label_strokes=request.label_strokes,
            identity=request.identity)
        result.parts = plan_parts(result.wing, options.balsa)
        result.dxf = {part.kind: encode_part(part, options.balsa)
                      for part in result.parts}
    except (ValueError, OverflowError, RecursionError) as error:
        result.wing = None
        result.parts = ()
        result.dxf = {}
        result.diagnostics.append(Diagnostic(
            'rib_conversion_failed', 'rib', str(error),
            request.identity, request.source))
    if result.ok and not result.wing.strokes:
        result.diagnostics.append(Diagnostic(
            'label_missing', 'rib',
            '文字線の指定がないため文字なしで出力しました。',
            request.identity, request.source))
    return result


def convert_ribs(requests, options=None):
    """Convert a batch of rib requests, preserving order."""
    options = options or ExecutionOptions()
    return [convert_rib(request, options) for request in requests]


def plan_nesting(results, settings, balsa=None):
    """Group successful results by nesting scope and pack sheets.

    Returns (sheets_by_key, held) where keys are
    (nesting_scope, kind) and held maps scope -> Diagnostic.
    Duplicate rib IDs inside one scope hold that scope; gaps do not.
    """
    groups = {}
    for result in results:
        if not result.ok:
            continue
        scope = result.source.nesting_scope or (
            f'{result.identity.team}/{result.identity.wing_id}')
        groups.setdefault(scope, []).append(result)
    sheets_by_key = {}
    held = {}
    for scope, members in groups.items():
        seen = {}
        for member in members:
            seen.setdefault(member.identity.rib_id, []).append(member)
        duplicates = [rib for rib, entries in seen.items()
                      if len(entries) > 1]
        if duplicates:
            held[scope] = Diagnostic(
                'nesting_held_duplicate', 'wing',
                f'同一翼・同一リブIDの重複があります: '
                f'{"、".join(sorted(duplicates))}。')
            continue
        for kind in ('balsa', 'triangle'):
            items = [(member.identity.display_name, part)
                     for member in members
                     for part in member.parts if part.kind == kind]
            if kind == 'triangle':
                items = items * settings.triangle_quantity
            if not items:
                continue
            sheets, info = pack_parts(items, settings)
            sheets_by_key[(scope, kind)] = (
                nesting_payload(sheets, settings, balsa), info)
    return sheets_by_key, held


def sha256(payload):
    return hashlib.sha256(payload).hexdigest()
