"""Build sketch masters from airfoil .dat files and per-rib parameters.

The per-run inputs are an airfoil ``.dat`` file (a single sequence of
coordinates, Selig order) and a parameter CSV whose rows carry the rib
name, the dat file name, and the chord length in millimetres.  Every
other value comes from the shared master-generation settings unless a
row overrides it.  The generated master uses the same schema as the
measured JSON masters, so the existing planning code consumes it
unchanged, and the generated master itself is saved with the outputs
so it can be inspected, edited, and fed back as a JSON master.

Coordinates in the generated master are centimetres in a canonical
frame: the leading-edge vertex at the origin side of the chord line,
the chord running from the leading edge to the trailing-edge apex.

One construction detail: triangle_geometry identifies the trailing-edge
apex as the common support vertex of the two trailing-guide endpoints,
which requires the boundary run from each endpoint to the apex to be
straight.  The generator therefore places each guide endpoint exactly
at the requested distance from the apex -- stepped one offset base
inside the surface when the offset outline is enabled, which
reproduces the step measured in the production masters (see
``_trailing_vertices``) -- and replaces the outline points between
each endpoint and the apex with the straight segment, provided those
points stay within STRAIGHTEN_LIMIT_CM of it; the actual deviation is
recorded in the master source.  When the aft section curves more than
the limit, every point is kept and the guide endpoints fall back to
the apex-adjacent vertices.
"""

from dataclasses import dataclass, fields
import csv
import io
import math
from pathlib import PurePosixPath, PureWindowsPath

from .csv_batch import decode_csv_bytes
from .dat_geometry import _point_in_polygon_2d


TOLERANCE_CM = 1e-6
STRAIGHTEN_LIMIT_CM = 0.05
_COLUMNS = ('rib', 'dat', 'chord_mm')
_OVERRIDES = ('spar_position_pct', 'spar_diameter_mm',
              'stringer3_position_pct', 'trailing_distance_mm')


def _finite(value, label):
    if type(value) in (int, float):
        try:
            number = float(value)
            if math.isfinite(number):
                return number
        except OverflowError:
            pass
    raise ValueError(f'{label}は有限の数で指定してください。')


_PCT_FIELDS = ('spar_position_pct', 'stringer_position_pct',
               'stringer1_position_pct', 'stringer2_position_pct',
               'stringer3_position_pct')
_POSITIVE_FIELDS = ('spar_diameter_mm', 'trailing_distance_mm',
                    'pipe_diameter_mm',
                    'stringer_side_mm', 'leading_edge_width_mm',
                    'leading_edge_length_mm', 'offset_base_mm',
                    'offset_wide_mm', 'offset_step_clearance_mm', 'offset_te_radius_mm',
                    'default_chord_mm')
_FINITE_FIELDS = ('spar_hole_offset_mm', 'spar_chord_offset_mm',
                  'pipe_offset_x_mm', 'pipe_offset_y_mm')
_BOOL_FIELDS = ('spar_enabled', 'pipe_enabled',
                'stringer_enabled', 'offset_enabled')
_SURFACE_FIELDS = ('stringer1_surface', 'stringer2_surface',
                   'stringer3_surface')
_SURFACES = ('upper', 'lower', 'both')
_CLOSURE_MODES = ('open', 'straight', 'sharp', 'loft')


@dataclass(frozen=True)
class DatMasterSettings:
    """Master-generation settings for airfoil .dat files.

    There are no built-in default values: every field starts
    unspecified (None) and must be supplied through a
    processing-settings JSON, the processing embedded in a
    conversion-request JSON, the settings dialog (settings.json),
    or the batch CSV itself.  Generation with an unspecified
    required field is an error naming the missing fields.
    Percentages are of the chord; lengths are millimetres.
    """

    spar_position_pct: float = None
    spar_diameter_mm: float = None
    stringer_position_pct: float = None
    trailing_distance_mm: float = None
    angle_of_attack_deg: float = None
    spar_enabled: bool = None
    spar_hole_offset_mm: float = None
    spar_chord_offset_mm: float = None
    pipe_enabled: bool = None
    pipe_offset_x_mm: float = None
    pipe_offset_y_mm: float = None
    pipe_diameter_mm: float = None
    stringer_enabled: bool = None
    stringer1_position_pct: float = None
    stringer2_position_pct: float = None
    stringer3_position_pct: float = None
    stringer1_surface: str = None
    stringer2_surface: str = None
    stringer3_surface: str = None
    stringer_side_mm: float = None
    leading_edge_width_mm: float = None
    leading_edge_length_mm: float = None
    offset_enabled: bool = None
    offset_base_mm: float = None
    offset_wide_mm: float = None
    offset_step_clearance_mm: float = None
    offset_te_radius_mm: float = None
    closure_mode: str = None
    default_chord_mm: float = None
    default_wing_no: str = ''
    default_master_no: str = ''

    def missing_fields(self):
        """Required-but-unspecified fields for master generation.

        Conditional groups are required only when their feature is
        enabled; an unspecified on/off switch is itself missing.
        ``stringer_position_pct`` (legacy build_master only) and the
        direct-dat default chord/numbers are route-specific and are
        checked by those routes, not here.
        """
        missing = []
        def need(*names):
            missing.extend(name for name in names
                           if getattr(self, name) is None)
        need('trailing_distance_mm', 'angle_of_attack_deg',
             'spar_enabled', 'pipe_enabled', 'stringer_enabled',
             'offset_enabled', 'closure_mode')
        if self.spar_enabled:
            need('spar_position_pct', 'spar_diameter_mm',
                 'spar_hole_offset_mm', 'spar_chord_offset_mm')
        if self.pipe_enabled:
            need('pipe_offset_x_mm', 'pipe_offset_y_mm',
                 'pipe_diameter_mm')
        if self.stringer_enabled:
            need('stringer1_position_pct', 'stringer2_position_pct',
                 'stringer3_position_pct', 'stringer1_surface',
                 'stringer2_surface', 'stringer3_surface',
                 'stringer_side_mm', 'leading_edge_width_mm',
                 'leading_edge_length_mm')
        if self.offset_enabled:
            need('offset_base_mm', 'offset_wide_mm',
                 'offset_step_clearance_mm', 'offset_te_radius_mm', 'stringer2_position_pct',
                 'stringer3_position_pct')
        seen = []
        for name in missing:
            if name not in seen:
                seen.append(name)
        return seen

    def require_complete(self, label='リブ生成の処理設定'):
        missing = self.missing_fields()
        if missing:
            raise ValueError(
                f'{label}が未指定です。不足項目: '
                + '、'.join(f'design.{name}' for name in missing)
                + '。処理設定JSON、設定画面、または一括CSVで'
                  '全項目を指定してください。')
        return self

    def __post_init__(self):
        for item in fields(self):
            value = getattr(self, item.name)
            if value is None and item.name not in (
                    'default_wing_no', 'default_master_no'):
                continue
            if item.name in _BOOL_FIELDS:
                if type(value) is not bool:
                    raise ValueError(f'{item.name}は真偽値で指定してください。')
            elif item.name in _SURFACE_FIELDS:
                if value not in _SURFACES:
                    raise ValueError(f'{item.name}は upper / lower / both のいずれかを指定してください。')
            elif item.name == 'closure_mode':
                if value not in _CLOSURE_MODES:
                    raise ValueError('closure_modeは open / straight / sharp / loft のいずれかを指定してください。')
            elif item.name in ('default_wing_no', 'default_master_no'):
                if not isinstance(value, str) or any(
                        c in value for c in ('\n', '\r', '\x00')):
                    raise ValueError(f'{item.name}は改行のない文字列で指定してください。')
                object.__setattr__(self, item.name, value.strip())
            elif item.name == 'angle_of_attack_deg':
                number = _finite(value, item.name)
                if not -90. < number < 90.:
                    raise ValueError('angle_of_attack_degは-90より大きく90未満の値を指定してください。')
                object.__setattr__(self, item.name, number)
            elif item.name in _FINITE_FIELDS:
                object.__setattr__(self, item.name, _finite(value, item.name))
            elif item.name in _POSITIVE_FIELDS:
                number = _finite(value, item.name)
                if number <= 0.:
                    raise ValueError(f'{item.name}は正の値を指定してください。')
                object.__setattr__(self, item.name, number)
            elif item.name in _PCT_FIELDS:
                number = _finite(value, item.name)
                if not 0. < number < 100.:
                    raise ValueError(f'{item.name}は0より大きく100未満の割合で指定してください。')
                object.__setattr__(self, item.name, number)




def parse_dat(text):
    """Return normalized outline points ``[(x, y), ...]`` in loop order.

    A leading line that does not hold two numbers is treated as the
    airfoil name line.  Coordinates are translated so the minimum x is
    0 and scaled so the chord span is 1.  Consecutive duplicate points
    and a closing point identical to the first point are dropped; the
    loop closes implicitly.
    """
    if not isinstance(text, str):
        raise ValueError('datの内容はテキストで指定してください。')
    points = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        cells = line.replace(',', ' ').split()
        try:
            if len(cells) != 2:
                raise ValueError
            point = (float(cells[0]), float(cells[1]))
            if not all(math.isfinite(value) for value in point):
                raise ValueError
        except ValueError:
            if points:
                raise ValueError(f'dat {number}行目を座標として読み取れません。') from None
            continue
        points.append(point)
    if len(points) < 8:
        raise ValueError('datの座標点が8点未満です。')
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    span = max(xs) - min(xs)
    if span <= 0.:
        raise ValueError('datの翼弦方向の広がりがありません。')
    if max(ys) - min(ys) > span:
        raise ValueError('datが単一列の翼型座標列の形式と一致しません。')
    x0 = min(xs)
    normalized = [((x - x0) / span, y / span) for x, y in points]
    deduped = []
    for point in normalized:
        if not deduped or math.dist(point, deduped[-1]) > 1e-12:
            deduped.append(point)
    if len(deduped) > 1 and math.dist(deduped[0], deduped[-1]) <= 1e-12:
        deduped.pop()
    if len(deduped) < 8:
        raise ValueError('datの座標点が8点未満です。')
    return deduped


def _signed_area(points):
    return sum(x1 * y2 - x2 * y1
               for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1])) / 2.


def _surface_pair(points, leading, trailing, fraction):
    """Intersect the chord-normal line at ``fraction`` with the outline.

    Returns the (lower, upper) intersection points as ``(x, y)`` tuples,
    taking the extreme intersections in y when more than two exist.
    """
    direction = (trailing[0] - leading[0], trailing[1] - leading[1])
    length = math.hypot(*direction)
    direction = (direction[0] / length, direction[1] / length)
    normal = (-direction[1], direction[0])
    base = (leading[0] + fraction * (trailing[0] - leading[0]),
            leading[1] + fraction * (trailing[1] - leading[1]))
    hits = []
    for a, b in zip(points, points[1:] + points[:1]):
        edge = (b[0] - a[0], b[1] - a[1])
        denominator = normal[0] * edge[1] - normal[1] * edge[0]
        if abs(denominator) <= 1e-15:
            continue
        offset = (a[0] - base[0], a[1] - base[1])
        u = (offset[0] * edge[1] - offset[1] * edge[0]) / denominator
        v = (offset[0] * normal[1] - offset[1] * normal[0]) / denominator
        if -1e-12 <= v <= 1. + 1e-12:
            hits.append((base[0] + u * normal[0], base[1] + u * normal[1]))
    if len(hits) < 2:
        raise ValueError('翼型輪郭との交点を決められません。')
    hits.sort(key=lambda point: point[1])
    return hits[0], hits[-1]


def _circle_point(points, chain, apex_point, radius):
    """Exact point on a chain at Euclidean distance ``radius`` from the apex.

    ``chain`` is ordered leading edge -> apex.  Walking from the apex
    toward the leading edge, the distance grows; the first segment that
    straddles the radius gives the intersection.  Returns the point and
    the chain position of the segment's apex-side vertex.
    """
    for position in range(len(chain) - 1, 0, -1):
        near = points[chain[position]]
        far = points[chain[position - 1]]
        if math.dist(far, apex_point) < radius:
            continue
        edge = (far[0] - near[0], far[1] - near[1])
        offset = (near[0] - apex_point[0], near[1] - apex_point[1])
        a = edge[0] ** 2 + edge[1] ** 2
        b = 2. * (offset[0] * edge[0] + offset[1] * edge[1])
        c = offset[0] ** 2 + offset[1] ** 2 - radius ** 2
        discriminant = b * b - 4. * a * c
        if a <= 0. or discriminant < 0.:
            continue
        for root in ((-b + math.sqrt(discriminant)) / (2. * a),
                     (-b - math.sqrt(discriminant)) / (2. * a)):
            if 0. <= root <= 1.:
                return (near[0] + root * edge[0], near[1] + root * edge[1]), position
    raise ValueError('後縁補助線の距離が翼型輪郭に届きません。')


def _chain_deviation(points, chain, endpoint_position):
    """Largest distance (cm) of the chain points between the endpoint and
    the apex from the straight segment that would replace them."""
    a = points[chain[endpoint_position]]
    b = points[chain[-1]]
    edge = (b[0] - a[0], b[1] - a[1])
    length = math.hypot(*edge)
    if length <= 0.:
        return 0.
    worst = 0.
    for index in chain[endpoint_position + 1:-1]:
        point = points[index]
        cross = (point[0] - a[0]) * edge[1] - (point[1] - a[1]) * edge[0]
        worst = max(worst, abs(cross) / length)
    return worst


def _step_point(apex, surface_point, radius, step_cm, loop):
    """Point stepped ``step_cm`` inward from a surface point near the apex.

    The measured masters place each trailing-guide endpoint exactly the
    trailing distance from the apex and exactly one base-offset step
    inside the surface: the surface point sits at
    ``sqrt(trailing_distance**2 - step**2)`` from the apex and the step
    is perpendicular to the apex direction, so the endpoint lands
    exactly on the requested circle.  Of the two perpendicular
    candidates the inward one -- toward the chord, and inside the
    outline loop -- is the endpoint.
    """
    vx = (surface_point[0] - apex[0]) / radius
    vy = (surface_point[1] - apex[1]) / radius
    reference = (apex[0] / 2., apex[1])
    normals = [(-vy, vx), (vy, -vx)]
    normals.sort(key=lambda normal: -(
        (reference[0] - surface_point[0]) * normal[0]
        + (reference[1] - surface_point[1]) * normal[1]))
    for nx, ny in normals:
        candidate = (surface_point[0] + step_cm * nx,
                     surface_point[1] + step_cm * ny)
        if _point_in_polygon_2d(candidate, loop, 1e-9):
            return candidate
    raise ValueError('後縁の段の位置を決められません'
                     '（後縁付近の翼厚が不足しています）。')


def _trailing_vertices(points, apex_index, trailing_radius, step_cm=None):
    """Insert the trailing-guide endpoints and straighten the aft runs.

    Returns ``(points, upper_vertex, lower_vertex, straightened_mm)``:
    the updated vertex list, the list indices of the two guide
    endpoints, and the straightening deviation in millimetres (None
    when nothing was straightened).

    Each endpoint is first computed exactly on its surface chain.  With
    ``step_cm`` (the base offset) the surface point is taken at
    ``sqrt(trailing_radius**2 - step_cm**2)`` from the apex and the
    endpoint is stepped that far inside it, so the endpoint lies
    exactly ``trailing_radius`` from the apex and the outline runs
    surface point -> endpoint -> apex: the step of the measured
    masters.  The runs from the endpoints to the apex are replaced by
    straight segments only when the dropped points stay within
    STRAIGHTEN_LIMIT_CM of them; otherwise every point is kept and the
    endpoints fall back to the apex-adjacent vertices.
    """
    points = list(points)
    apex = points[apex_index]

    def chains():
        forward = list(range(0, apex_index + 1))
        backward = [0] + list(range(len(points) - 1, apex_index - 1, -1))

        def mean_height(chain):
            interior = chain[1:-1] if len(chain) > 2 else chain
            return sum(points[i][1] for i in interior) / len(interior)

        if mean_height(forward) >= mean_height(backward):
            return forward, backward
        return backward, forward

    upper_chain, lower_chain = chains()
    if step_cm is not None:
        if not 0. < step_cm < trailing_radius:
            raise ValueError('後縁の段は後縁補助線の距離より小さくしてください。')
        surface_radius = math.sqrt(trailing_radius ** 2 - step_cm ** 2)
    else:
        surface_radius = trailing_radius
    exact = {}
    insertions = []
    for label, chain in (('upper', upper_chain), ('lower', lower_chain)):
        point, position = _circle_point(points, chain, apex, surface_radius)
        near = points[chain[position]]
        far = points[chain[position - 1]]
        if math.dist(point, near) <= 1e-12 or math.dist(point, far) <= 1e-12:
            exact[label] = near if math.dist(point, near) <= math.dist(point, far) else far
            continue
        if chain[position - 1] == (chain[position] - 1) % len(points):
            insertions.append((chain[position], point))
        else:
            insertions.append((chain[position] + 1, point))
        exact[label] = point
    for index, point in sorted(insertions, reverse=True):
        points.insert(index, point)
    if insertions:
        apex_index = points.index(apex)
        upper_chain, lower_chain = chains()
    positions = {label: chain.index(points.index(exact[label]))
                 for label, chain in (('upper', upper_chain),
                                      ('lower', lower_chain))}
    # The straightening criterion is the surface's own deviation from
    # the straight run to the apex; the step, when present, is an
    # intentional offset of that run and is not part of the deviation.
    deviation_cm = max(
        _chain_deviation(points, upper_chain, positions['upper']),
        _chain_deviation(points, lower_chain, positions['lower']))
    if deviation_cm > STRAIGHTEN_LIMIT_CM:
        return points, upper_chain[-2], lower_chain[-2], None
    if step_cm is None:
        dropped = set(upper_chain[positions['upper'] + 1:-1]) \
            | set(lower_chain[positions['lower'] + 1:-1])
        straightened_mm = None
        if dropped:
            straightened_mm = deviation_cm * 10.
            points = [point for index, point in enumerate(points)
                      if index not in dropped]
        return (points, points.index(exact['upper']),
                points.index(exact['lower']), straightened_mm)
    stepped = {label: _step_point(apex, exact[label], surface_radius,
                                  step_cm, points)
               for label in ('upper', 'lower')}
    insertions = []
    for label, chain in (('upper', upper_chain), ('lower', lower_chain)):
        surface_index = points.index(exact[label])
        if chain[positions[label] + 1] == (surface_index + 1) % len(points):
            insertions.append((surface_index + 1, stepped[label]))
        else:
            insertions.append((surface_index, stepped[label]))
    for index, point in sorted(insertions, reverse=True):
        points.insert(index, point)
    apex_index = points.index(apex)
    upper_chain, lower_chain = chains()
    positions = {label: chain.index(points.index(stepped[label]))
                 for label, chain in (('upper', upper_chain),
                                      ('lower', lower_chain))}
    dropped = set(upper_chain[positions['upper'] + 1:-1]) \
        | set(lower_chain[positions['lower'] + 1:-1])
    if dropped:
        points = [point for index, point in enumerate(points)
                  if index not in dropped]
    return (points, points.index(stepped['upper']),
            points.index(stepped['lower']), deviation_cm * 10.)


def build_master(name, points, chord_mm, settings=None, overrides=None,
                 dat_name=None):
    """Assemble one schema-v1 master dict in centimetres from normalized points."""
    if settings is None:
        settings = DatMasterSettings()
    if not isinstance(settings, DatMasterSettings):
        raise ValueError('マスター生成の共通設定はDatMasterSettingsで指定してください。')
    values = {item.name: getattr(settings, item.name) for item in fields(settings)}
    # ``overrides`` may be a whole parameter-CSV row; only the override
    # columns participate here (the row's dat/chord_mm keys are the
    # caller's own inputs, already validated by read_parameter_csv).
    for key in _OVERRIDES:
        value = (overrides or {}).get(key)
        if value is not None:
            values[key] = value
    params = DatMasterSettings(**values)
    params.require_complete()
    if params.stringer_position_pct is None:
        raise ValueError(
            'リブ生成の処理設定が未指定です。不足項目: '
            'design.stringer_position_pct。')
    chord = _finite(chord_mm, '翼弦長')
    if chord <= 0.:
        raise ValueError('翼弦長は正の値を指定してください。')
    chord_cm = chord / 10.

    scaled = [(x * chord_cm, y * chord_cm) for x, y in points]
    if _signed_area(scaled) < 0.:
        scaled.reverse()
    count = len(scaled)
    leading_index = min(range(count), key=lambda i: (scaled[i][0], abs(scaled[i][1])))
    scaled = scaled[leading_index:] + scaled[:leading_index]
    leading = scaled[0]
    # The apex is the vertex with the largest projection on the chord
    # direction.  Take the direction from the maximum-x vertex first,
    # then confirm the apex is unique along it.
    seed = scaled[max(range(count), key=lambda i: scaled[i][0])]
    direction = (seed[0] - leading[0], seed[1] - leading[1])
    span = math.hypot(*direction)
    direction = (direction[0] / span, direction[1] / span)
    projections = [(point[0] - leading[0]) * direction[0]
                   + (point[1] - leading[1]) * direction[1] for point in scaled]
    apex_index = max(range(count), key=lambda i: projections[i])
    trailing = scaled[apex_index]
    if sum(1 for value in projections
           if projections[apex_index] - value <= TOLERANCE_CM) > 1:
        raise ValueError('後縁の頂点を一意に決められません。')

    # Normalise the frame: rotate every point about the leading edge
    # so the chord (leading -> trailing) lies exactly on the +x axis.
    # A dat's foremost outline point generally sits slightly above or
    # below the trailing-edge level (about 0.34% of the chord for the
    # bundled NACA 3418), so without this rotation the whole master
    # inherits a tilt of about 0.2 degrees against its own chord.
    chord_vector = (trailing[0] - leading[0], trailing[1] - leading[1])
    chord_length = math.hypot(*chord_vector)
    cos_a = chord_vector[0] / chord_length
    sin_a = chord_vector[1] / chord_length
    scaled = [((point[0] - leading[0]) * cos_a
               + (point[1] - leading[1]) * sin_a,
               -(point[0] - leading[0]) * sin_a
               + (point[1] - leading[1]) * cos_a)
              for point in scaled]
    # Snap the apex onto the axis (its rotated y is float noise) so the
    # vertex stays findable by value in the outline list below.
    scaled[apex_index] = (chord_length, 0.)
    leading = scaled[0]
    trailing = scaled[apex_index]

    # Trailing guide endpoints and the aft runs: the shared
    # construction (see _trailing_vertices).  With the offset outline
    # enabled, the endpoints carry the measured masters' step of one
    # base offset inside the surface.
    trailing_radius = params.trailing_distance_mm / 10.
    if trailing_radius >= span:
        raise ValueError('後縁補助線の距離が翼弦長以上です。')
    step_cm = (params.offset_base_mm / 10. if params.offset_enabled
               else None)
    scaled, upper_vertex, lower_vertex, straightened_mm = \
        _trailing_vertices(scaled, apex_index, trailing_radius, step_cm)
    count = len(scaled)

    segments = [dict(start=[*scaled[i], 0.], end=[*scaled[(i + 1) % count], 0.],
                     line=i, t_start=0., t_end=1.) for i in range(count)]

    def point3(point):
        return [point[0], point[1], 0.]

    spar_fraction = params.spar_position_pct / 100.
    _, spar_upper = _surface_pair(scaled, leading, trailing, spar_fraction)
    spar_base = (leading[0] + spar_fraction * (trailing[0] - leading[0]),
                 leading[1] + spar_fraction * (trailing[1] - leading[1]))
    spar_center = [(spar_base[0] + spar_upper[0]) / 2.,
                   (spar_base[1] + spar_upper[1]) / 2., 0.]

    stringer_fraction = params.stringer_position_pct / 100.
    stringer_lower, stringer_upper = _surface_pair(
        scaled, leading, trailing, stringer_fraction)
    anchor_lower, anchor_upper = _surface_pair(scaled, leading, trailing, 0.30)
    interior_anchor = [(anchor_lower[0] + anchor_upper[0]) / 2.,
                       (anchor_lower[1] + anchor_upper[1]) / 2., 0.]

    source = dict(kind='dat',
                  dat_file=(PureWindowsPath(str(dat_name)).name
                            if dat_name else dat_name),
                  chord_mm=chord)
    if straightened_mm is not None:
        source['trailing_straightened_deviation_mm'] = round(straightened_mm, 3)

    return dict(
        schema_version=1, units='cm', name=name,
        source=source,
        tolerance_cm=TOLERANCE_CM,
        inner_outline=dict(
            segments=segments,
            interior_anchor=interior_anchor,
            connection_anchors=[point3(stringer_upper), point3(stringer_lower),
                                point3(trailing), point3(leading)],
        ),
        guides=dict(
            chord=dict(start=point3(leading), end=point3(trailing)),
            horizontal=dict(start=point3(leading),
                            end=[leading[0] + 0.8 * span, leading[1], 0.]),
            stringer=dict(start=point3(stringer_upper), end=point3(stringer_lower)),
            trailing=dict(start=point3(scaled[upper_vertex]),
                          end=point3(scaled[lower_vertex])),
        ),
        original_holes=[dict(center=spar_center,
                             radius_cm=params.spar_diameter_mm / 20.)],
        spar_hole_index=0,
    )


def is_parameter_csv(raw):
    """True when the CSV header names the dat-based parameter columns.

    The header is the first non-blank row, parsed with the CSV
    reader exactly as conversion parses it.
    """
    if not isinstance(raw, (bytes, bytearray)):
        return False
    try:
        text = decode_csv_bytes(bytes(raw))
        reader = csv.reader(io.StringIO(text, newline=''), strict=True)
        for row in reader:
            if not any(cell.strip() for cell in row):
                continue
            columns = {cell.strip() for cell in row}
            return ('dat' in columns and 'chord_mm' in columns
                    and 'element' not in columns)
    except (UnicodeDecodeError, csv.Error):
        return False
    return False


def _row_number(value, column):
    if value is None or value.strip() == '':
        return None
    try:
        number = float(value)
    except ValueError:
        raise ValueError(f'{column}は数値で指定してください。') from None
    if not math.isfinite(number):
        raise ValueError(f'{column}は有限の数で指定してください。')
    return number


def parse_parameter_csv(raw):
    """Format-level parse: (entries, references).

    Entries are ordered ``(rib_name, row_or_None, error_or_None)``
    and references are ``(original_line, dat_name)`` for every row
    whose dat cell is present, valid row or not.  This single parse
    determines the columns, original line numbers and referenced
    DAT files for both assignment checking and conversion.
    File-level format failures raise ValueError (never treated as
    "no references").  A bad data row invalidates only its own rib,
    mirroring read_csv_masters.
    """
    if not isinstance(raw, (bytes, bytearray)):
        raise ValueError('パラメータCSV全体: 入力はバイト列で指定してください。')
    try:
        text = decode_csv_bytes(bytes(raw))
    except UnicodeDecodeError as error:
        raise ValueError('パラメータCSV全体: UTF-8（BOM可）またはShift_JISで保存してください。') from error
    if not text.strip() or '\x00' in text:
        raise ValueError('パラメータCSV全体: ファイルが空か、NUL文字を含んでいます。')
    reader = csv.reader(io.StringIO(text, newline=''), strict=True)
    header = None
    try:
        for cells in reader:
            if not any(cell.strip() for cell in cells):
                continue
            header = [column.strip() for column in cells]
            break
    except csv.Error as error:
        raise ValueError('パラメータCSV全体: 見出し行を読み取れません。') from error
    if header is None:
        raise ValueError('パラメータCSV全体: 見出し行を読み取れません。')
    allowed = set(_COLUMNS) | set(_OVERRIDES)
    if len(header) != len(set(header)) or '' in header \
            or not set(_COLUMNS) <= set(header) or not set(header) <= allowed:
        raise ValueError('パラメータCSV全体: 見出しは rib, dat, chord_mm を必須とし、'
                         '任意列は ' + ', '.join(_OVERRIDES) + ' です。')
    results = []
    references = []
    seen = set()
    first_line = reader.line_num
    try:
        for cells in reader:
            number = first_line + 1
            first_line = reader.line_num
            if not any(cell.strip() for cell in cells):
                continue
            values = {key: (cells[index].strip() if index < len(cells) else '')
                      for index, key in enumerate(header)}
            if values.get('dat'):
                references.append((number, values['dat']))
            name = values['rib']
            label = name or f'（rib未指定・CSV {number}行目）'
            try:
                if len(cells) != len(header):
                    raise ValueError(f'列数が見出しの{len(header)}列と一致しません（{len(cells)}列）。')
                if not name or any(c in name for c in ('\n', '\r', '\x00')):
                    raise ValueError('ribに改行のないリブ名を指定してください。')
                if name in seen:
                    raise ValueError('ribが重複しています。')
                dat = values['dat']
                if not dat:
                    raise ValueError('datが空です。')
                if PurePosixPath(dat).is_absolute() or PureWindowsPath(dat).is_absolute():
                    raise ValueError('datはCSVからの相対パスで指定してください。')
                chord = _row_number(values['chord_mm'], 'chord_mm')
                if chord is None or chord <= 0.:
                    raise ValueError('chord_mmは正の値を指定してください。')
                row = dict(dat=dat, chord_mm=chord)
                for column in _OVERRIDES:
                    row[column] = _row_number(values.get(column), column)
                DatMasterSettings(**{key: value for key, value in row.items()
                                     if key in _OVERRIDES and value is not None})
                seen.add(name)
                results.append((name, row, None))
            except ValueError as error:
                results.append((label, None, f'CSV {number}行目: {error}'))
    except csv.Error as error:
        raise ValueError(f'パラメータCSV全体: {reader.line_num}行目付近の引用符または区切りが不正です。') from error
    if not results:
        raise ValueError('パラメータCSV全体: リブのデータ行がありません。')
    return results, references


def read_parameter_csv(raw):
    """Ordered ``(rib_name, row_or_None, error_or_None)`` entries."""
    return parse_parameter_csv(raw)[0]
