"""DAT parsing and import planning. No Fusion dependency; lengths in cm."""
from dataclasses import dataclass, replace
import math
from pathlib import Path

MAX_POINTS = 20000
MAX_BYTES = 8 * 1024 * 1024

# Tolerance for the geometry checks and the post-creation
# verification: 0.001 mm. Dimensions are guaranteed accurate to
# 0.01 mm (Issue #19); the tolerance is fixed here so it does not
# depend on the host application's own tolerance setting.
TOLERANCE_CM = 1e-4


class DatError(ValueError):
    pass


@dataclass(frozen=True)
class DatData:
    name: str
    dimensions: int
    points: tuple
    line_numbers: tuple


@dataclass(frozen=True)
class ImportPlan:
    points: tuple
    edges: tuple
    closed: bool
    closure_mode: str = 'open'
    tip: tuple = ()
    extension_lengths_cm: tuple = ()
    target_chord_cm: float = 0.0
    chord_axis: int = 0
    cm_per_unit: float = 1.0
    angle_of_attack_deg: float = 0.0
    chord_line: tuple = ()
    spar_hole_center: tuple = ()
    spar_hole_perpendicular: tuple = ()
    stringer_perpendiculars: tuple = ()
    stringer_notches: tuple = ()
    leading_edge_notch: tuple = ()
    spar_hole_offset_cm: float = 0.0
    outline_offset_cm: tuple = ()
    offset_points: tuple = ()
    offset_edges: tuple = ()
    spar_hole_chord_offset_cm: float = 0.0
    offset_step_links: tuple = ()
    leading_edge_links: tuple = ()
    pipe_hole_center: tuple = ()
    pipe_hole_offset_cm: tuple = ()
    warnings: tuple = ()


def decode_dat_bytes(raw):
    """Decode DAT bytes exactly as read_dat does for a file."""
    if len(raw) > MAX_BYTES:
        raise DatError('ファイルが8 MiBを超えています。')
    for encoding in ('utf-8-sig', 'cp932'):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            pass
    raise DatError('UTF-8またはCP932のテキストとして読み取れません。')


def read_dat(path):
    """Read without replacement characters or changing the source file."""
    with Path(path).open('rb') as stream:
        raw = stream.read(MAX_BYTES + 1)
    return decode_dat_bytes(raw)


def parse_dat(text, *, first_line_is_name=True):
    """XFLR5: first nonempty line is a name, then a single XY or XYZ chain.

    Numeric foil names are allowed. Disable first_line_is_name explicitly for
    headerless data. Blank lines never split, reorder, or reverse the chain.
    """
    name = ''
    points, lines = [], []
    dimensions = None
    need_name = first_line_is_name
    for number, raw in enumerate(text.lstrip('\ufeff').splitlines(), 1):
        row = raw.strip()
        if not row:
            continue
        if need_name:
            name = row
            need_name = False
            continue
        # Comment syntax is an extension to plain XFLR5 coordinate data.
        row = row.split('#', 1)[0].split('!', 1)[0].strip()
        if not row:
            continue
        tokens = row.replace(',', ' ').split()
        if len(tokens) not in (2, 3):
            raise DatError(f'{number}行目: X Y または X Y Z の2列・3列が必要です。')
        if dimensions is not None and len(tokens) != dimensions:
            raise DatError(f'{number}行目: 2列と3列が混在しています。')
        try:
            values = tuple(float(token.replace('D', 'E').replace('d', 'e'))
                           for token in tokens)
        except ValueError as exc:
            raise DatError(f'{number}行目: 座標を数値として読み取れません。') from exc
        if not all(math.isfinite(value) for value in values):
            raise DatError(f'{number}行目: NaN・無限大は使用できません。')
        dimensions = len(values)
        points.append(values if dimensions == 3 else values + (0.0,))
        lines.append(number)
        if len(points) > MAX_POINTS:
            raise DatError(f'座標が{MAX_POINTS}点を超えています。')
    if len(points) < 2:
        raise DatError('2点以上の座標が必要です。先頭行の設定も確認してください。')
    return DatData(name, dimensions, tuple(points), tuple(lines))


def _subtract(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _cross(a, b):
    return (a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2],
            a[0]*b[1] - a[1]*b[0])


def _dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def _sharp_tip(points, tolerance_cm):
    """Intersect outward terminal rays in full XYZ; never project to XY.

    P + t*u = Q + s*v, where u and v are unit outward directions.
    With w=Q-P and n=u cross v:
        t = ((w cross v) dot n) / (n dot n)
        s = ((w cross u) dot n) / (n dot n).
    A candidate on the first ray is accepted only when it also lies on the
    second ray within Fusion's length tolerance. No midpoint is invented.
    """
    if len(points) < 4:
        raise DatError('後縁を延長するには4点以上の座標が必要です。')
    p, q = points[0], points[-1]
    du = _subtract(p, points[1])
    dv = _subtract(q, points[-2])
    u = tuple(x / math.hypot(*du) for x in du)
    v = tuple(x / math.hypot(*dv) for x in dv)
    normal = _cross(u, v)
    denominator = _dot(normal, normal)
    if not math.isfinite(denominator) or denominator <= 1e-24:
        raise DatError('後縁の上下端の線が平行またはほぼ平行で、交点を一意に決められません。')
    w = _subtract(q, p)
    t = _dot(_cross(w, v), normal) / denominator
    s = _dot(_cross(w, u), normal) / denominator
    if not all(math.isfinite(value) for value in (t, s)):
        raise DatError('後縁の交点計算が数値範囲を超えました。')
    tip = tuple(x + t*d for x, d in zip(p, u))
    other = tuple(x + s*d for x, d in zip(q, v))
    if not all(math.isfinite(value) for value in tip + other):
        raise DatError('後縁の交点座標が数値範囲を超えました。')
    if math.dist(tip, other) > tolerance_cm:
        raise DatError('後縁の上下端の線は3D空間で交わりません。XYへの投影や平均化は行いません。')
    if min(t, s) <= tolerance_cm:
        raise DatError('後縁の交点が両端の外向き延長上にないか、延長が許容差以下です。'
                       '元の線分のトリムは行いません。')
    if any(math.dist(tip, point) <= tolerance_cm for point in points):
        raise DatError('後縁の交点が既存のDAT座標と許容差内で重なります。')
    return tip, (t, s)


LOFT_SEGMENTS = 16


def _loft_closure_points(points, tolerance_cm):
    """Sample a cubic Hermite curve that closes the trailing edge smoothly.

    The curve runs from the last point back to the first. Its tangent at
    each end continues the adjoining terminal segment, so the closure is
    tangent-continuous with both surfaces; each tangent's magnitude equals
    the trailing-edge thickness (the distance between the two endpoints).
    The curve is divided into LOFT_SEGMENTS straight segments and only the
    interior sample points are returned.
    """
    if len(points) < 3:
        raise DatError('後縁を曲線で閉じるには3点以上の座標が必要です。')
    start, end = points[-1], points[0]
    thickness = math.dist(start, end)

    def scaled_unit(vector):
        length = math.hypot(*vector)
        return tuple(value / length * thickness for value in vector)

    m_start = scaled_unit(_subtract(start, points[-2]))
    m_end = scaled_unit(_subtract(points[1], end))
    samples = []
    for step in range(1, LOFT_SEGMENTS):
        t = step / LOFT_SEGMENTS
        t2, t3 = t * t, t * t * t
        weights = (2 * t3 - 3 * t2 + 1, t3 - 2 * t2 + t,
                   -2 * t3 + 3 * t2, t3 - t2)
        w0, w1, w2, w3 = weights
        point = tuple(w0 * a + w1 * ma + w2 * b + w3 * mb
                      for a, ma, b, mb in zip(start, m_start, end, m_end))
        if not all(math.isfinite(value) for value in point):
            raise DatError('後縁曲線の座標が数値範囲を超えました。')
        samples.append(point)
    return tuple(samples)


def _validate_edges(points, edges, line_numbers, tolerance_cm):
    def label(index):
        return f'{line_numbers[index]}行目' if index < len(line_numbers) else '追加した後縁頂点'

    seen = set()
    for a, b in edges:
        if math.dist(points[a], points[b]) <= tolerance_cm:
            raise DatError(f'{label(a)}と{label(b)}: '
                           '重複点またはFusionの許容差以下の線分です。自動削除しません。')
        key = tuple(sorted((points[a], points[b])))
        if key in seen:
            raise DatError('同じ線分の重複・往復があります。自動修正しません。')
        seen.add(key)


def _build_geometry(data, points, mode, tolerance_cm):
    """Build a chain in the supplied units; no coordinate rescaling here."""
    edges = [(i, i + 1) for i in range(len(points) - 1)]
    _validate_edges(points, edges, data.line_numbers, tolerance_cm)
    repeated_end = points[0] == points[-1]
    closed = repeated_end or mode != 'open'
    if closed and len(set(points)) < 3:
        raise DatError('閉じる場合は異なる座標が3点以上必要です。')
    if not repeated_end and math.dist(points[0], points[-1]) <= tolerance_cm:
        raise DatError('先頭と末尾が異なる座標ですがFusionの許容差内です。'
                       '自動的に同一点へ丸めることはできません。')
    tip, lengths = (), ()
    if not repeated_end:
        if mode == 'straight':
            edges.append((len(points) - 1, 0))
        elif mode == 'sharp':
            tip, lengths = _sharp_tip(points, tolerance_cm)
            tip_index = len(points)
            points += (tip,)
            edges.extend(((tip_index - 1, tip_index), (tip_index, 0)))
        elif mode == 'loft':
            interior = _loft_closure_points(points, tolerance_cm)
            first_index = len(points)
            points += interior
            chain = list(range(first_index - 1, len(points))) + [0]
            edges.extend(zip(chain, chain[1:]))
    _validate_edges(points, edges, data.line_numbers, tolerance_cm)
    return ImportPlan(points, tuple(edges), closed, mode, tip, lengths)


def _validate_options(mode, tolerance_cm):
    if mode not in ('open', 'straight', 'sharp', 'loft'):
        raise DatError('後縁処理は open / straight / sharp / loft のいずれかを指定してください。')
    if not math.isfinite(tolerance_cm) or tolerance_cm <= 0:
        raise DatError('Fusionの点許容差を取得できません。')


def prepare_import(data, *, cm_per_unit, close=False, tolerance_cm,
                   closure_mode=None):
    """Legacy v1.0/v1.1 API: scale raw coordinates first, then close."""
    mode = closure_mode if closure_mode is not None else ('straight' if close else 'open')
    _validate_options(mode, tolerance_cm)
    if closure_mode is not None and close:
        raise DatError('closeとclosure_modeは同時に指定しないでください。')
    if not math.isfinite(cm_per_unit) or cm_per_unit <= 0:
        raise DatError('DATの1座標単位に対応する長さは正の有限値にしてください。')
    points = tuple(tuple(value * cm_per_unit for value in point)
                   for point in data.points)
    if not all(math.isfinite(value) for point in points for value in point):
        raise DatError('単位換算後の座標が数値範囲を超えています。')
    return replace(_build_geometry(data, points, mode, tolerance_cm),
                   cm_per_unit=cm_per_unit)


def _axis_span(points, axis):
    return max(point[axis] for point in points) - min(point[axis] for point in points)


def _rotate_for_angle_of_attack(points, source_count, angle_deg, chord_axis,
                                centre=None):
    """Rotate scaled points in the chord plane about the leading-edge point.

    The centre is the source point with the smallest chord-axis coordinate
    (the first one on ties); no other leading-edge position is inferred.
    An explicit centre may be given to rotate a companion point set
    (the offset outline) about the main outline's leading-edge point.
    The in-plane axis paired with the chord axis is Y for an X chord and X
    for a Y chord; the remaining coordinate is unchanged. A positive angle
    raises the leading edge: in (chord, in-plane) coordinates the rotation
    is (u, v) -> (u cos a + v sin a, -u sin a + v cos a), so the trailing
    end moves toward the negative side of the in-plane axis. Rotation is
    rigid, so segment lengths and extension lengths are preserved.
    """
    if angle_deg == 0.0:
        return points
    plane_axis = 1 if chord_axis == 0 else 0
    if centre is None:
        centre = min(points[:source_count],
                     key=lambda point: point[chord_axis])
    radians = math.radians(angle_deg)
    cos_a, sin_a = math.cos(radians), math.sin(radians)
    rotated = []
    for point in points:
        du = point[chord_axis] - centre[chord_axis]
        dv = point[plane_axis] - centre[plane_axis]
        result = list(point)
        result[chord_axis] = centre[chord_axis] + du * cos_a + dv * sin_a
        result[plane_axis] = centre[plane_axis] - du * sin_a + dv * cos_a
        rotated.append(tuple(result))
    return tuple(rotated)


def _chord_frame(points, source_count, has_tip, chord_axis,
                 leading_index=None):
    """Chord-line frame on the FINAL geometry.

    The chord line runs from the leading-edge point (the source point with
    the smallest chord-axis coordinate) to the trailing-edge point: the
    added tip when present, otherwise the midpoint of the two source
    endpoints. Returns the in-plane axis, the leading-edge index, the two
    endpoints, the chord vector, and the unit direction perpendicular to
    the chord line within the chord plane.

    leading_index pins the leading-edge point to a known source index.
    Callers that rotated the points pass the index taken before the
    rotation: after a rotation a neighbouring source point can hold
    the smallest chord-axis coordinate, and re-detecting it would move
    the leading edge off the rotation centre (the leading-edge slot
    failed at nonzero angles of attack on a section whose nose
    points are dense).
    """
    plane_axis = 1 if chord_axis == 0 else 0
    source = points[:source_count]
    if leading_index is not None:
        le_index = leading_index
    else:
        le_index = min(range(source_count),
                       key=lambda i: source[i][chord_axis])
    leading = source[le_index]
    if has_tip:
        trailing = points[-1]
    else:
        trailing = tuple((a + b) / 2 for a, b in zip(source[0], source[-1]))
    chord_vec = _subtract(trailing, leading)
    chord_length = math.hypot(*chord_vec)
    chord_dir = tuple(value / chord_length for value in chord_vec)
    across = tuple((1.0 if i == plane_axis else 0.0)
                   - chord_dir[plane_axis] * chord_dir[i] for i in range(3))
    across_length = math.hypot(*across)
    if not math.isfinite(across_length) or across_length <= 1e-12:
        raise DatError('翼弦線に垂直な方向を決められません。')
    direction = tuple(value / across_length for value in across)
    return plane_axis, le_index, leading, trailing, chord_vec, direction


def _chain_hit(points, edges, edge_range, foot, direction, chord_axis,
               plane_axis, message):
    """Intersect a perpendicular line with one surface chain.

    Only the edges in edge_range are considered: range(le_index) is the
    upper chain (first source point up to the leading edge) and
    range(le_index, source_count - 1) is the lower chain (leading edge
    back to the last source point). The line through the foot along
    direction is used, so the same call finds hits on either side of
    the chord line; the intersection nearest the foot is returned as
    (hit, edge_index, u).
    """
    def plane(point):
        return (point[chord_axis], point[plane_axis])

    f2, d2 = plane(foot), plane(direction)
    best = None
    for edge_index in edge_range:
        a_index, b_index = edges[edge_index]
        a, b = points[a_index], points[b_index]
        a2, b2 = plane(a), plane(b)
        ex, ey = b2[0] - a2[0], b2[1] - a2[1]
        denominator = d2[0] * ey - d2[1] * ex
        if abs(denominator) <= 1e-15:
            continue
        wx, wy = a2[0] - f2[0], a2[1] - f2[1]
        s = (wx * ey - wy * ex) / denominator
        u = (wx * d2[1] - wy * d2[0]) / denominator
        if not (-1e-12 <= u <= 1 + 1e-12) or not math.isfinite(s):
            continue
        u = min(1.0, max(0.0, u))
        if best is None or abs(s) < abs(best[0]):
            best = (s, a, b, u, edge_index)
    if best is None:
        raise DatError(message)
    _, a, b, u, edge_index = best
    hit = tuple(x + u * (y - x) for x, y in zip(a, b))
    return hit, edge_index, u


def _spar_hole(points, edges, source_count, has_tip, chord_axis, ratio,
               offset_cm=0.0, chord_offset_cm=0.0, leading_index=None):
    """Chord line and spar-hole centre on the FINAL geometry.

    At the point a ratio of the way along the chord line, the
    perpendicular to the chord line within the chord plane is intersected
    with the upper-surface chain. The centre is the midpoint between the
    foot of the perpendicular on the chord line and that intersection,
    shifted by offset_cm along the perpendicular from the foot toward
    the intersection (a negative offset moves it toward the chord line)
    and by chord_offset_cm along the chord line from the leading edge
    toward the trailing edge (a negative value moves it toward the
    leading edge). Together the two shifts place the centre anywhere
    in the chord plane (the centre must be movable by an arbitrary
    amount from the midpoint, e.g. to account for dihedral). Returns the chord line,
    the centre, and the perpendicular segment (foot, intersection) so
    the caller can draw it as a construction line.
    """
    (plane_axis, le_index, leading, trailing,
     chord_vec, direction) = _chord_frame(points, source_count, has_tip,
                                          chord_axis, leading_index)
    foot = tuple(a + ratio * v for a, v in zip(leading, chord_vec))
    hit, _, _ = _chain_hit(points, edges, range(le_index), foot, direction,
                           chord_axis, plane_axis,
                           '指定した桁穴位置の垂線が翼型の上面と交わりません。')
    center = tuple((x + y) / 2 for x, y in zip(foot, hit))
    if offset_cm:
        span = math.dist(foot, hit)
        if not math.isfinite(span) or span <= 1e-12:
            raise DatError('桁穴のオフセット方向を決められません。')
        center = tuple(c + offset_cm * (h - f) / span
                       for c, f, h in zip(center, foot, hit))
    if chord_offset_cm:
        chord_length = math.hypot(*chord_vec)
        if not math.isfinite(chord_length) or chord_length <= 1e-12:
            raise DatError('桁穴のオフセット方向を決められません。')
        center = tuple(c + chord_offset_cm * v / chord_length
                       for c, v in zip(center, chord_vec))
    return (leading, trailing), center, (foot, hit)


def _point_in_polygon_2d(point, polygon, tolerance):
    """True when point is inside or on the boundary of a 2D polygon.

    The polygon is given as an ordered loop (not repeated at the end).
    Points within tolerance of any edge count as on the boundary.
    """
    x, y = point
    count = len(polygon)
    for index in range(count):
        ax, ay = polygon[index]
        bx, by = polygon[(index + 1) % count]
        ex, ey = bx - ax, by - ay
        length2 = ex * ex + ey * ey
        weight = 0.0 if length2 <= 0 else min(
            1.0, max(0.0, ((x - ax) * ex + (y - ay) * ey) / length2))
        closest = (ax + weight * ex, ay + weight * ey)
        if math.hypot(x - closest[0], y - closest[1]) <= tolerance:
            return True
    inside = False
    for index in range(count):
        ax, ay = polygon[index]
        bx, by = polygon[(index + 1) % count]
        if (ay > y) != (by > y):
            crossing_x = ax + (y - ay) * (bx - ax) / (by - ay)
            if x < crossing_x:
                inside = not inside
    return inside


def _check_notch_inside(quad, polygon, chord_axis, plane_axis, tolerance_cm,
                        label):
    """A notch must lie within the airfoil's closed curve.

    Every corner of the notch quad, and the midpoints of its two walls
    and its bottom, must be inside or on the original outline polygon;
    the opening edge lies on the surface chain by construction.
    """
    def plane(point):
        return (point[chord_axis], point[plane_axis])

    polygon2d = tuple(plane(point) for point in polygon)
    checks = list(quad)
    # The quad's first three edges are its two walls and its bottom;
    # the fourth edge (opening end back to opening start) is the opening
    # on the surface chain and needs no check.
    for a, b in zip(quad, quad[1:]):
        checks.append(tuple((x + y) / 2 for x, y in zip(a, b)))
    for point in checks:
        if not _point_in_polygon_2d(plane(point), polygon2d, tolerance_cm):
            raise DatError(f'{label}が翼型の閉曲線内に収まりません。'
                           '位置と寸法を確認してください。')


def _stringer_segments(points, edges, source_count, has_tip, chord_axis,
                       ratios, surfaces, frame=None, leading_index=None):
    """Chord line and stringer perpendicular segments on the FINAL geometry.

    Uses the same chord frame as _spar_hole. For each ratio and each of
    its surfaces ('upper', 'lower', or both), the segment runs from the
    foot of the perpendicular on the chord line to its intersection
    with that surface's chain; that intersection is the mark at the
    centre of the stringer notch opening. Returns the chord line, the
    segments in request order (upper before lower for 'both'), one job
    per segment — (chain id, edge index, parameter along the edge,
    foot, hit) — plus the leading-edge index and the in-plane axis, so
    the caller can build the notches. With frame given — (leading,
    trailing, chord_vec, direction) computed on another point set —
    the feet are taken on that chord line while the chains are the
    given points' chains; this places the stringers on the offset
    outline while their positions stay defined on the main outline's
    chord line.
    """
    (plane_axis, le_index, leading, trailing,
     chord_vec, direction) = _chord_frame(points, source_count, has_tip,
                                          chord_axis, leading_index)
    if frame is not None:
        leading, trailing, chord_vec, direction = frame
    segments, jobs = [], []
    for ratio, surface in zip(ratios, surfaces):
        foot = tuple(a + ratio * v for a, v in zip(leading, chord_vec))
        targets = (('upper', range(le_index),
                    '指定したストリンガー位置の垂線が翼型の上面と交わりません。'),
                   ('lower', range(le_index, source_count - 1),
                    '指定したストリンガー位置の垂線が翼型の下面と交わりません。'))
        for chain_id, edge_range, message in targets:
            if surface != 'both' and surface != chain_id:
                continue
            hit, edge_index, u = _chain_hit(
                points, edges, edge_range, foot, direction, chord_axis,
                plane_axis, message)
            segments.append((foot, hit))
            jobs.append((chain_id, edge_index, u, foot, hit))
    return ((leading, trailing), tuple(segments), tuple(jobs),
            le_index, plane_axis)


def _splice_chain(chain, jobs, side_cm, chord_axis, plane_axis,
                  tolerance_cm, label, polygon=(), splice=True):
    """Compute one square notch per job on a single surface chain.

    Each job is (local edge index, parameter along the edge, foot,
    hit) with the hit on that edge. The notch is an exact square in
    the mark's frame: the mark is the midpoint of the square's
    opening edge, the bottom corners sit half a side along the
    tangent of the chain segment containing the mark and one side
    deep along its inward normal, and each wall runs along that
    normal through the square's opening corner until it meets the
    chain; the chain is cut at those meeting points. (Walking the
    opening endpoints along the chain instead would let a step of
    the offset outline inside the opening consume arc length and
    shift the opening sideways against the bottom, leaving a
    trapezoid — Issue #17.) The interior side is decided against the
    original outline polygon (the polygon argument): the side of the
    surface segment on which a point half a side deep from the mark
    lies inside the polygon. (Deciding by the chord line instead would
    point outward wherever a surface lies on the far side of the chord
    line, e.g. the lower surface of a cambered airfoil at 70% chord.)
    With splice (the default) the points strictly inside the opening
    are replaced by the four notch corners (opening start, bottom
    start, bottom end, opening end) and the rebuilt chain is
    returned. Without splice the chain is returned unchanged and
    only the corner quadruples are used: the caller draws the
    notch's three inner sides (both walls and the bottom) as
    separate lines while the opening side stays the chain itself
    (Issue #35). Returns the chain and the corner quadruples in
    job order.
    """
    def plane(point):
        return (point[chord_axis], point[plane_axis])

    cumulative = [0.0]
    for a, b in zip(chain, chain[1:]):
        a2, b2 = plane(a), plane(b)
        cumulative.append(cumulative[-1] + math.hypot(b2[0] - a2[0],
                                                      b2[1] - a2[1]))
    total = cumulative[-1]

    def at(arc):
        for k in range(len(chain) - 1):
            if cumulative[k] <= arc <= cumulative[k + 1] or k == len(chain) - 2:
                length = cumulative[k + 1] - cumulative[k]
                weight = 0.0 if length <= 0 else (arc - cumulative[k]) / length
                weight = min(1.0, max(0.0, weight))
                return tuple(x + weight * (y - x)
                             for x, y in zip(chain[k], chain[k + 1]))
        return chain[-1]

    intervals = []
    for edge_index, u, foot, hit in jobs:
        a, b = chain[edge_index], chain[edge_index + 1]
        a2, b2 = plane(a), plane(b)
        ex, ey = b2[0] - a2[0], b2[1] - a2[1]
        segment_length = math.hypot(ex, ey)
        tangent = (ex / segment_length, ey / segment_length)
        normal = (-tangent[1], tangent[0])
        toward_foot = (foot[chord_axis] - hit[chord_axis],
                       foot[plane_axis] - hit[plane_axis])
        facing = normal[0] * toward_foot[0] + normal[1] * toward_foot[1]
        if abs(facing) <= 1e-12:
            raise DatError('ストリンガーの窪みの向きを決められません。')
        if facing < 0:
            normal = (-normal[0], -normal[1])
        if polygon:
            # Prefer the side that is actually inside the airfoil: a
            # test point half a side deep from the mark must lie inside
            # the original outline polygon. The chord-line side (chosen
            # above) is only the fallback when both sides test inside
            # or both outside (the containment check then decides).
            def tests_inside(candidate):
                probe = (hit[chord_axis] + candidate[0] * side_cm / 2,
                         hit[plane_axis] + candidate[1] * side_cm / 2)
                return _point_in_polygon_2d(
                    probe, tuple(plane(p) for p in polygon), tolerance_cm)

            flipped = (-normal[0], -normal[1])
            if not tests_inside(normal) and tests_inside(flipped):
                normal = flipped
        hit_arc = cumulative[edge_index] + u * segment_length
        nominal_start = hit_arc - side_cm / 2
        nominal_end = hit_arc + side_cm / 2
        if nominal_start < -1e-9 or nominal_end > total + 1e-9:
            raise DatError(f'ストリンガーの窪みが{label}の端を超えます。'
                           '位置と一辺の長さを確認してください。')

        def frame(dx, dy):
            result = list(hit)
            result[chord_axis] = (hit[chord_axis]
                                  + dx * tangent[0] + dy * normal[0])
            result[plane_axis] = (hit[plane_axis]
                                  + dx * tangent[1] + dy * normal[1])
            return tuple(result)

        # Each wall is the line along the inward normal through the
        # square's opening corner; where it meets the chain is the
        # opening endpoint. The meeting closest in arc length to the
        # nominal opening position wins. A step segment of the offset
        # outline runs parallel to the wall and is skipped by the
        # determinant test, so the wall meets the chain on the far
        # side of the step and the notch stays a square.
        def wall_meet(sign):
            corner2 = plane(frame(sign * side_cm / 2, 0.0))
            target = hit_arc + sign * side_cm / 2
            best = None
            for k in range(len(chain) - 1):
                seg_start, seg_end = cumulative[k], cumulative[k + 1]
                if (seg_end < target - side_cm
                        or seg_start > target + side_cm):
                    continue
                a2, b2 = plane(chain[k]), plane(chain[k + 1])
                ex, ey = b2[0] - a2[0], b2[1] - a2[1]
                det = normal[1] * ex - normal[0] * ey
                if abs(det) <= 1e-12:
                    continue
                dx, dy = a2[0] - corner2[0], a2[1] - corner2[1]
                weight = (normal[0] * dy - normal[1] * dx) / det
                if weight < -1e-9 or weight > 1 + 1e-9:
                    continue
                weight = min(1.0, max(0.0, weight))
                arc = seg_start + weight * (seg_end - seg_start)
                if sign < 0 and arc > hit_arc + 1e-9:
                    continue
                if sign > 0 and arc < hit_arc - 1e-9:
                    continue
                if (best is None
                        or abs(arc - target) < abs(best[0] - target)):
                    point = tuple(x + weight * (y - x) for x, y in
                                  zip(chain[k], chain[k + 1]))
                    best = (arc, point)
            if best is not None:
                return best
            arc = min(total, max(0.0, target))
            return arc, at(arc)

        start, opening_start = wall_meet(-1)
        end, opening_end = wall_meet(1)
        quad = (opening_start, frame(-side_cm / 2, side_cm),
                frame(side_cm / 2, side_cm), opening_end)
        if polygon:
            _check_notch_inside(quad, polygon, chord_axis, plane_axis,
                                tolerance_cm, 'ストリンガーの窪み')
        intervals.append((start, end, quad))
    ordered = sorted(intervals, key=lambda item: item[0])
    for previous, following in zip(ordered, ordered[1:]):
        if following[0] < previous[1] - 1e-9:
            raise DatError('ストリンガーの窪み同士が重なります。'
                           '位置と一辺の長さを確認してください。')
    notches = tuple(quad for _, _, quad in intervals)
    if not splice:
        return tuple(chain), notches
    new_chain, index = [], 0
    for start, end, quad in ordered:
        while index < len(chain) and cumulative[index] < start - 1e-9:
            new_chain.append(chain[index])
            index += 1
        while index < len(chain) and cumulative[index] <= end + 1e-9:
            index += 1
        new_chain.extend(quad)
    while index < len(chain):
        new_chain.append(chain[index])
        index += 1
    for a, b in zip(new_chain, new_chain[1:]):
        if math.dist(a, b) <= tolerance_cm:
            raise DatError('ストリンガーの窪みが小さすぎるか、輪郭の点と重なります。')
    notches = tuple(quad for _, _, quad in intervals)
    return tuple(new_chain), notches


def _stringer_notches(points, edges, source_count, le_index, plane_axis,
                      jobs, side_cm, chord_axis, tolerance_cm, splice=True):
    """Cut the stringer notches into the upper and lower chains.

    The upper chain is points[:le_index + 1] and the lower chain is
    points[le_index:source_count]; they share the leading-edge point.
    The rebuilt outline is the new upper chain followed by the new
    lower chain without its duplicated first point, then the points
    appended by the trailing-edge processing. The source chain edges
    are rebuilt as consecutive pairs over the new outline; the
    remaining edges (trailing-edge closure) are remapped: index 0
    stays 0, the last source point stays the last outline point, and
    appended points shift by the number of inserted points.
    """
    upper_jobs = [(edge_index, u, foot, hit)
                  for chain_id, edge_index, u, foot, hit in jobs
                  if chain_id == 'upper']
    lower_jobs = [(edge_index - le_index, u, foot, hit)
                  for chain_id, edge_index, u, foot, hit in jobs
                  if chain_id == 'lower']
    new_upper, upper_quads = _splice_chain(
        points[:le_index + 1], upper_jobs, side_cm, chord_axis, plane_axis,
        tolerance_cm, '上面', polygon=points, splice=splice)
    new_lower, lower_quads = _splice_chain(
        points[le_index:source_count], lower_jobs, side_cm, chord_axis,
        plane_axis, tolerance_cm, '下面', polygon=points, splice=splice)
    new_outline = new_upper + new_lower[1:]
    shift = len(new_outline) - source_count
    new_points = new_outline + points[source_count:]

    def remap(point_index):
        if point_index == 0:
            return 0
        if point_index >= source_count:
            return point_index + shift
        if point_index == source_count - 1:
            return len(new_outline) - 1
        return point_index

    new_edges = (tuple((i, i + 1) for i in range(len(new_outline) - 1))
                 + tuple((remap(a), remap(b))
                         for a, b in edges[source_count - 1:]))
    quads = {}
    for position, quad in zip(
            (i for i, job in enumerate(jobs) if job[0] == 'upper'),
            upper_quads):
        quads[position] = quad
    for position, quad in zip(
            (i for i, job in enumerate(jobs) if job[0] == 'lower'),
            lower_quads):
        quads[position] = quad
    notches = tuple(quads[i] for i in range(len(jobs)))
    return new_points, new_edges, notches


def _rebuild_outline(points, edges, outline_count, new_outline):
    """Replace the outline part of points/edges with a new outline.

    Edges before the trailing-edge closure are the consecutive outline
    pairs; closure edges are remapped with the same rule as
    _stringer_notches (first point fixed, last outline point fixed,
    appended points shifted).
    """
    shift = len(new_outline) - outline_count
    new_points = tuple(new_outline) + points[outline_count:]

    def remap(point_index):
        if point_index == 0:
            return 0
        if point_index >= outline_count:
            return point_index + shift
        if point_index == outline_count - 1:
            return len(new_outline) - 1
        return point_index

    new_edges = (tuple((i, i + 1) for i in range(len(new_outline) - 1))
                 + tuple((remap(a), remap(b))
                         for a, b in edges[outline_count - 1:]))
    return new_points, new_edges


def _leading_edge_notch(points, edges, outline_count, leading, chord_dir,
                        direction, width_cm, length_cm, chord_axis,
                        plane_axis, tolerance_cm, polygon_points=()):
    """Place the leading-edge stringer slot on the outline.

    The slot is the rectangle whose long sides (length_cm) run along
    the chord direction and whose short side (width_cm) is centred on
    the leading-edge point: the virtual rectangle spans from the
    leading edge, width_cm across, length_cm toward the trailing edge.
    Its two inner corners must lie within the airfoil's closed curve.
    Like the stringer notches (Issues #35 and #38), the outline is
    not cut: the original airfoil shape stays and closes the slot,
    and the returned quadruple (upper intersection, inner upper
    corner, inner lower corner, lower intersection) gives the three
    inner sides to draw, their ends on the outline where the long
    sides meet the upper and lower chains. Returns the points and
    edges unchanged and that quadruple.
    """
    def plane(point):
        return (point[chord_axis], point[plane_axis])

    outline = points[:outline_count]
    le_index = min(range(outline_count),
                   key=lambda i: math.dist(outline[i], leading))
    if math.dist(outline[le_index], leading) > tolerance_cm:
        raise DatError('前縁点が輪郭上に見つかりません。')
    # Orient the across direction toward the upper chain: the point
    # just before the leading edge on the outline belongs to it.
    across = direction
    if le_index > 0:
        neighbour = _subtract(outline[le_index - 1], leading)
        if _dot(neighbour, across) < 0:
            across = tuple(-value for value in across)
    half = width_cm / 2
    inner_upper = tuple(a + length_cm * c + half * p
                        for a, c, p in zip(leading, chord_dir, across))
    inner_lower = tuple(a + length_cm * c - half * p
                        for a, c, p in zip(leading, chord_dir, across))
    # Containment is judged against the airfoil's own closed curve,
    # not against the outline already cut by the stringer notches: a
    # nearby notch (e.g. at 5%) must not make the rectangle "outside".
    polygon2d = tuple(plane(point)
                      for point in (polygon_points or points))
    for corner in (inner_upper, inner_lower):
        if not _point_in_polygon_2d(plane(corner), polygon2d, tolerance_cm):
            raise DatError('前縁ストリンガー用穴の長方形が翼型の閉曲線内に'
                           '収まりません。寸法を確認してください。')

    def wall_hit(origin, inner, segment_range):
        origin2, inner2 = plane(origin), plane(inner)
        best = None
        for k in segment_range:
            a2, b2 = plane(outline[k]), plane(outline[k + 1])
            ex, ey = b2[0] - a2[0], b2[1] - a2[1]
            dx, dy = inner2[0] - origin2[0], inner2[1] - origin2[1]
            denominator = dx * ey - dy * ex
            if abs(denominator) <= 1e-15:
                continue
            wx, wy = a2[0] - origin2[0], a2[1] - origin2[1]
            t = (wx * ey - wy * ex) / denominator
            u = (wx * dy - wy * dx) / denominator
            if not (-1e-12 <= t <= 1 + 1e-12 and -1e-12 <= u <= 1 + 1e-12):
                continue
            if best is None or t < best[0]:
                best = (t, k)
        return best

    upper_origin = tuple(a + half * p for a, p in zip(leading, across))
    lower_origin = tuple(a - half * p for a, p in zip(leading, across))
    upper = wall_hit(upper_origin, inner_upper, range(le_index - 1, -1, -1))
    lower = wall_hit(lower_origin, inner_lower,
                     range(le_index, outline_count - 1))
    if upper is None or lower is None:
        raise DatError('前縁ストリンガー用穴の長辺が翼型の輪郭と交わりません。'
                       '寸法を確認してください。')
    _, upper_k = upper
    _, lower_k = lower
    upper_hit = None
    # Recompute the upper/lower hit points on their outline segments.
    def segment_hit(origin, inner, k):
        o2, i2 = plane(origin), plane(inner)
        a, b = outline[k], outline[k + 1]
        a2, b2 = plane(a), plane(b)
        ex, ey = b2[0] - a2[0], b2[1] - a2[1]
        dx, dy = i2[0] - o2[0], i2[1] - o2[1]
        denominator = dx * ey - dy * ex
        wx, wy = a2[0] - o2[0], a2[1] - o2[1]
        u = min(1.0, max(0.0, (wx * dy - wy * dx) / denominator))
        return tuple(x + u * (y - x) for x, y in zip(a, b))

    upper_hit = segment_hit(upper_origin, inner_upper, upper_k)
    lower_hit = segment_hit(lower_origin, inner_lower, lower_k)
    quad = (upper_hit, inner_upper, inner_lower, lower_hit)
    for a, b in zip(quad, quad[1:]):
        if math.dist(a, b) <= tolerance_cm:
            raise DatError('前縁ストリンガー用穴が小さすぎるか、輪郭の点と重なります。')
    return points, edges, quad


def _leading_edge_links(quad, main_points, chord_dir, chord_axis,
                        plane_axis):
    """Connect the leading-edge slot to the outer (main) outline.

    When the offset outline is drawn, the slot sits on it (the inner
    frame); each long side's line is extended forward from its hit
    on the offset outline to the main outline, giving two segments
    on the walls' own lines (Issue #38), as the offset step links
    connect the outlines along the step (Issue #35).
    """
    def plane(point):
        return (point[chord_axis], point[plane_axis])

    links = []
    for hit in (quad[0], quad[3]):
        origin = plane(hit)
        direction = (-chord_dir[chord_axis], -chord_dir[plane_axis])
        best = None
        for a, b in zip(main_points, main_points[1:]):
            a2, b2 = plane(a), plane(b)
            ex, ey = b2[0] - a2[0], b2[1] - a2[1]
            denominator = direction[0] * ey - direction[1] * ex
            if abs(denominator) <= 1e-15:
                continue
            wx, wy = a2[0] - origin[0], a2[1] - origin[1]
            t = (wx * ey - wy * ex) / denominator
            u = (wx * direction[1] - wy * direction[0]) / denominator
            if t <= 1e-12 or not (-1e-12 <= u <= 1 + 1e-12):
                continue
            if best is None or t < best[0]:
                best = (t, a, b, min(1.0, max(0.0, u)))
        if best is None:
            raise DatError('前縁ストリンガー用穴の長辺の延長が主輪郭と'
                           '交わりません。')
        _, a, b, u = best
        end = tuple(x + u * (y - x) for x, y in zip(a, b))
        links.append((hit, end))
    return tuple(links)


def _offset_outline(points, edges, source_count, has_tip, chord_axis,
                    base_cm, wide_cm, lower_ratio, upper_ratio,
                    te_radius_cm, tolerance_cm, notch_side_cm=None,
                    *, step_clearance_cm):
    """Offset the scaled outline inward by a regionally varying amount.

    The offset is toward the inside of the airfoil. The amount is wide_cm along the outline from the
    lower-surface point at lower_ratio, through the leading edge, up
    to the upper-surface point at upper_ratio, and also within
    te_radius_cm of the trailing-edge point; it is base_cm everywhere
    else. Each vertex carries the amount of its own position and moves
    along the bisector of its two adjacent edges' inward normals, at
    the distance that puts it exactly that amount from both edge
    lines. (Intersecting per-edge offset lines instead would throw
    the intersection far away wherever the amount changes on a nearly
    straight chain.) Coincident points (a closed DAT's duplicated
    endpoints) move together. Where the adjacent edges nearly
    reverse (a hairpin sample), the displacement is clamped to two
    and a half times the amount so the point cannot spike across
    the airfoil. The resulting loop is then trimmed at its
    self-intersections, like a CAD offset: where the airfoil is
    locally thinner than twice the amount (a nearly closed trailing
    edge is the usual case) the two branches cross, and the cut
    leaves their crossing as a sharp point instead of a blunt wad
    of centreline points; a hairpin at the leading edge is cut away
    the same way. If no vertex can take its full amount, or the
    trimmed loop leaves the original outline or loses its winding,
    the offset is rejected as too large for the airfoil. The added
    trailing-edge tip is not offset as a vertex: the offset outline
    closes at the miter of the two tip segments' offset lines (the
    midpoint of the two moved trailing-edge endpoints when no
    usable miter exists), or at the crossing that replaced them
    when the end was trimmed. The result is
    an additional polyline inside the outline (the outline itself is
    not moved). No edge may reverse; otherwise
    the offset is rejected. Where the amount changes along an edge,
    the boundary point is inserted with both amounts so the line
    steps sharply at the boundary instead of ramping. When notch_side_cm is given, the two
    stringer region boundaries are not at the marks themselves:
    each sits step_clearance_cm toward the leading edge from the
    leading-edge-side edge of that boundary's stringer notch, whose
    opening spans half the notch side either way from the mark
    along the chain ; this also keeps a
    step from ever falling inside a notch opening. Returns the
    offset points, their edges, the number of loop points (all but
    the trailing-edge tip), and the step links: for each boundary
    — the two stringer boundaries and the trailing-edge radius
    boundaries alike — whose step survives trimming, the segment
    from the boundary point on the main outline to the step's near
    image, lying on the step's own line, connecting the main and
    offset outlines (Issue #35; the near image, so the link does
    not duplicate the step segment itself, Issue #40).
    """
    (plane_axis, le_index, leading, trailing,
     chord_vec, _direction) = _chord_frame(points, source_count, has_tip,
                                           chord_axis)

    def plane(point):
        return (point[chord_axis], point[plane_axis])

    # The added trailing-edge tip is not offset as a vertex: where
    # the trailing edge is thinner than twice the offset, the offset
    # surfaces meet before the tip and its miter step overshoots the
    # whole wedge. The source loop is offset with the trailing edge
    # closed by the segment between its endpoints, and the offset
    # outline's trailing-edge point is placed afterwards at the
    # miter of the two tip segments' offset lines (see the ring
    # assembly below).
    work_count = source_count if has_tip else len(points)
    work_edges = tuple(
        (a, b) for a, b in edges
        if a < work_count and b < work_count)
    if has_tip:
        work_edges += ((source_count - 1, 0),)
    pts2 = tuple(plane(point) for point in points[:work_count])
    leading2, trailing2 = plane(leading), plane(trailing)
    # The outline the offset must stay inside is the full outline,
    # including the added trailing-edge tip. The source loop closed
    # by the trailing-edge face (pts2) excludes the extension wedge,
    # so a miter point landing in the wedge — whenever the extension
    # is longer than the miter setback, e.g. a long-chord rib — is wrongly judged outside it (Issue #26).
    outline2 = pts2 + ((trailing2,) if has_tip else ())
    chord_length = math.hypot(chord_vec[chord_axis], chord_vec[plane_axis])
    chord_dir = ((trailing2[0] - leading2[0]) / chord_length,
                 (trailing2[1] - leading2[1]) / chord_length)
    ring_arc = [0.0]
    for index in range(work_count - 1):
        ring_arc.append(ring_arc[-1]
                        + math.dist(pts2[index], pts2[index + 1]))
    boundary_arcs = None
    if notch_side_cm is not None:
        # The boundary marks are the stringer marks at the region
        # ratios, found exactly as _stringer_segments finds them.
        def mark_arc(ratio, edge_range, chain_start, message):
            foot = tuple(a + ratio * v
                         for a, v in zip(leading, chord_vec))
            _, edge_index, u = _chain_hit(
                points, edges, edge_range, foot, _direction, chord_axis,
                plane_axis, message)
            arc = 0.0
            for k in range(chain_start, edge_index):
                arc += math.dist(plane(points[k]), plane(points[k + 1]))
            return arc + u * math.dist(plane(points[edge_index]),
                                       plane(points[edge_index + 1]))

        upper_hit = mark_arc(
            upper_ratio, range(le_index), 0,
            '指定したストリンガー位置の垂線が翼型の上面と交わりません。')
        lower_hit = mark_arc(
            lower_ratio, range(le_index, source_count - 1), le_index,
            '指定したストリンガー位置の垂線が翼型の下面と交わりません。')
        shift = notch_side_cm / 2 + step_clearance_cm
        upper_boundary = upper_hit + shift
        lower_boundary = lower_hit - shift
        if (not 0.0 < upper_boundary < ring_arc[le_index]
                or not 0.0 < lower_boundary
                < ring_arc[-1] - ring_arc[le_index]):
            raise DatError('オフセット値の変化位置が翼型の端を超えます。'
                           'ストリンガー位置と一辺を確認してください。')
        boundary_arcs = (upper_boundary, lower_boundary)

    def vertex_amount(index):
        point = pts2[index]
        if math.dist(point, trailing2) <= te_radius_cm:
            return wide_cm
        if boundary_arcs is not None:
            if index <= le_index:
                return (wide_cm if ring_arc[index] >= boundary_arcs[0]
                        else base_cm)
            return (wide_cm
                    if ring_arc[index] - ring_arc[le_index]
                    <= boundary_arcs[1]
                    else base_cm)
        ratio = ((point[0] - leading2[0]) * chord_dir[0]
                 + (point[1] - leading2[1]) * chord_dir[1]) / chord_length
        if index <= le_index:
            return wide_cm if ratio <= upper_ratio else base_cm
        return wide_cm if ratio <= lower_ratio else base_cm

    def amount_at(point, chain):
        """Whether the wide amount applies at an arbitrary outline point."""
        if math.dist(point, trailing2) <= te_radius_cm:
            return True
        ratio = ((point[0] - leading2[0]) * chord_dir[0]
                 + (point[1] - leading2[1]) * chord_dir[1]) / chord_length
        if chain == 'upper':
            return ratio <= upper_ratio
        if chain == 'lower':
            return ratio <= lower_ratio
        return False

    def loop_chain(a, b):
        if {a, b} == {0, work_count - 1}:
            return 'both'
        if max(a, b) <= le_index:
            return 'upper'
        if min(a, b) >= le_index:
            return 'lower'
        return 'both'

    area2 = 0.0
    for index in range(len(pts2)):
        x1, y1 = pts2[index]
        x2, y2 = pts2[(index + 1) % len(pts2)]
        area2 += x1 * y2 - x2 * y1
    if area2 == 0:
        raise DatError('輪郭のオフセット方向を決められません。')
    ccw = area2 > 0

    def inward_normal(a, b):
        ex, ey = pts2[b][0] - pts2[a][0], pts2[b][1] - pts2[a][1]
        length = math.hypot(ex, ey)
        ex, ey = ex / length, ey / length
        return (-ey, ex) if ccw else (ey, -ex)

    edge_data = []
    for a, b in work_edges:
        if math.dist(pts2[a], pts2[b]) <= tolerance_cm:
            edge_data.append(None)
            continue
        edge_data.append(inward_normal(a, b))

    groups = {}
    for index, point in enumerate(pts2):
        for key, members in groups.items():
            if math.dist(point, pts2[key]) <= tolerance_cm:
                members.append(index)
                break
        else:
            groups[index] = [index]

    moved = [None] * work_count
    moved_full = [False] * work_count
    any_full_amount = False
    for key, members in groups.items():
        adjacent = []
        for edge_index, (a, b) in enumerate(work_edges):
            if edge_data[edge_index] is None:
                continue
            if a in members or b in members:
                if edge_index not in adjacent:
                    adjacent.append(edge_index)
        vx, vy = pts2[key]
        amount = vertex_amount(key)
        if adjacent:
            mx = sum(edge_data[i][0] for i in adjacent)
            my = sum(edge_data[i][1] for i in adjacent)
            norm2 = mx * mx + my * my
            if norm2 > 1e-12:
                # The bisector point at 2d/|m|^2 * m is exactly
                # `amount` away from both adjacent edge lines.
                factor = 2 * amount / norm2
                point2 = (vx + mx * factor, vy + my * factor)
            else:
                nx, ny = edge_data[adjacent[0]]
                point2 = (vx + nx * amount, vy + ny * amount)
        else:
            point2 = (vx, vy)
        # Where the adjacent edges nearly reverse (a hairpin sample),
        # the exact bisector point shoots far along the bisector;
        # clamp the displacement so the loop stays trimmable instead
        # of spiking across the airfoil.
        dx, dy = point2[0] - vx, point2[1] - vy
        displacement = math.hypot(dx, dy)
        full = displacement <= 2.5 * amount + 1e-12
        if not full and displacement > 0:
            scale = 2.5 * amount / displacement
            point2 = (vx + dx * scale, vy + dy * scale)
        if full:
            any_full_amount = True
        for index in members:
            moved[index] = point2
            moved_full[index] = full

    new_area2 = 0.0
    for index in range(len(moved)):
        x1, y1 = moved[index]
        x2, y2 = moved[(index + 1) % len(moved)]
        new_area2 += x1 * y2 - x2 * y1
    # An offset larger than the local inradius inverts the loop: the
    # moved vertices can still lie inside the original outline, so
    # containment alone does not catch it. A full inversion flips
    # the signed area, checked here; a partial inversion folds the
    # loop onto itself and is resolved by the trimming below, whose
    # result must still lie at (nearly) the full amount from the
    # outline — an oversized offset's surviving loop sits much
    # closer, which the post-trim check rejects.
    if (new_area2 == 0 or (new_area2 > 0) != ccw
            or not any_full_amount):
        raise DatError('輪郭のオフセットが翼型の内側に収まりません。'
                       'オフセット量を確認してください。')
    # Region boundaries are sharp steps, not ramps: where the
    # amount changes along an edge,
    # the boundary point on the edge is inserted twice — once with
    # each side's amount, both images on the edge's inward normal —
    # so the offset line runs at one amount, steps at a right angle
    # toward the other offset line exactly at the boundary (e.g. at
    # 40 mm from the trailing-edge point), and continues at the other
    # amount. The virtual trailing-edge closing segment carries no
    # step: both its endpoints are inside the radius region.
    #
    # A boundary that falls on an existing vertex (within the
    # tolerance) is not inside either adjacent edge, so the edge
    # scan below would miss it and the amount would ramp diagonally
    # to the next vertex (Issue #41). Such vertices are detected
    # here and stepped at the vertex itself, along its bisector;
    # edge candidates within the tolerance of an endpoint are
    # suppressed in favour of the vertex step.
    def state_near(vertex, neighbour, arc_offset):
        """Wide-region state just beside a vertex, toward neighbour."""
        point_v, point_n = pts2[vertex], pts2[neighbour]
        edge_length = math.dist(point_v, point_n)
        step = min(10 * tolerance_cm, edge_length / 4) if edge_length else 0
        ratio = step / edge_length if edge_length else 0
        point = tuple(x + (y - x) * ratio
                      for x, y in zip(point_v, point_n))
        if math.dist(point, trailing2) <= te_radius_cm:
            return True
        if boundary_arcs is not None:
            arc = ring_arc[vertex] + arc_offset * step
            if vertex <= le_index and neighbour <= le_index:
                return arc >= boundary_arcs[0]
            if vertex >= le_index and neighbour >= le_index:
                return arc - ring_arc[le_index] <= boundary_arcs[1]
            return True  # beside the leading edge: wide on both chains
        return amount_at(point, loop_chain(vertex, neighbour))

    boundary_vertices = set()
    if boundary_arcs is not None:
        for index in range(work_count):
            if (abs(ring_arc[index] - boundary_arcs[0]) <= tolerance_cm
                    or abs(ring_arc[index] - ring_arc[le_index]
                           - boundary_arcs[1]) <= tolerance_cm):
                boundary_vertices.add(index)
    else:
        for index in range(work_count):
            point = pts2[index]
            ratio = ((point[0] - leading2[0]) * chord_dir[0]
                     + (point[1] - leading2[1]) * chord_dir[1]) / chord_length
            threshold = (upper_ratio if index <= le_index
                         else lower_ratio)
            if abs(ratio - threshold) * chord_length <= tolerance_cm:
                boundary_vertices.add(index)
    if te_radius_cm > 0:
        for index in range(work_count):
            if abs(math.dist(pts2[index], trailing2)
                   - te_radius_cm) <= tolerance_cm:
                boundary_vertices.add(index)
    vertex_steps = {}
    for index in boundary_vertices:
        before = state_near(index, (index - 1) % work_count, -1)
        after = state_near(index, (index + 1) % work_count, +1)
        if before != after:
            vertex_steps[index] = (wide_cm if before else base_cm,
                                   wide_cm if after else base_cm)
    work_index = {edge: i for i, edge in enumerate(work_edges)}
    flips = {}
    for a, b in edges:
        if a >= work_count or b >= work_count:
            continue  # the trailing-edge tip edges carry no step
        wi = work_index.get((a, b))
        if wi is None or edge_data[wi] is None:
            continue
        chain = loop_chain(a, b)
        pa, pb = pts2[a], pts2[b]
        candidates = []
        arc_a = arc_b = None
        if chain in ('upper', 'lower'):
            if boundary_arcs is not None:
                if chain == 'upper':
                    arc_a, arc_b = ring_arc[a], ring_arc[b]
                    boundary = boundary_arcs[0]
                else:
                    arc_a = ring_arc[a] - ring_arc[le_index]
                    arc_b = ring_arc[b] - ring_arc[le_index]
                    boundary = boundary_arcs[1]
                if arc_a < boundary < arc_b:
                    candidates.append(
                        ((boundary - arc_a) / (arc_b - arc_a), True))
            else:
                threshold = upper_ratio if chain == 'upper' else lower_ratio

                def ratio_at(point):
                    return ((point[0] - leading2[0]) * chord_dir[0]
                            + (point[1] - leading2[1]) * chord_dir[1]) / chord_length

                ra, rb = ratio_at(pa), ratio_at(pb)
                if rb != ra:
                    t = (threshold - ra) / (rb - ra)
                    if 0.0 < t < 1.0:
                        candidates.append((t, True))
        if te_radius_cm > 0:
            ex, ey = pb[0] - pa[0], pb[1] - pa[1]
            fx, fy = pa[0] - trailing2[0], pa[1] - trailing2[1]
            qa = ex * ex + ey * ey
            if qa > 0:
                qb = 2 * (fx * ex + fy * ey)
                qc = fx * fx + fy * fy - te_radius_cm ** 2
                disc = qb * qb - 4 * qa * qc
                if disc >= 0:
                    root = math.sqrt(disc)
                    for t in ((-qb - root) / (2 * qa),
                              (-qb + root) / (2 * qa)):
                        if 0.0 < t < 1.0:
                            candidates.append((t, True))
        # A candidate within the tolerance of an endpoint is a
        # vertex boundary (Issue #41), stepped at the vertex.
        edge_length = math.dist(pa, pb)
        candidates = [(t, is_boundary) for t, is_boundary in candidates
                      if min(t, 1 - t) * edge_length > tolerance_cm]
        if not candidates:
            continue
        by_t = {}
        for t, is_boundary in candidates:
            by_t[t] = by_t.get(t, False) or is_boundary
        candidates = sorted(by_t.items())
        bounds = [0.0] + [t for t, _ in candidates] + [1.0]
        states = []
        for lo, hi in zip(bounds, bounds[1:]):
            mid_t = (lo + hi) / 2
            mid = tuple(x + (y - x) * mid_t for x, y in zip(pa, pb))
            if boundary_arcs is not None and arc_a is not None:
                mid_arc = arc_a + mid_t * (arc_b - arc_a)
                if math.dist(mid, trailing2) <= te_radius_cm:
                    states.append(True)
                elif chain == 'upper':
                    states.append(mid_arc >= boundary_arcs[0])
                else:
                    states.append(mid_arc <= boundary_arcs[1])
            else:
                states.append(amount_at(mid, chain))
        nx, ny = edge_data[wi]
        edge_flips = []
        for (t, is_boundary), before, after in zip(candidates, states,
                                                   states[1:]):
            if before == after or not 1e-9 < t < 1 - 1e-9:
                continue
            px = pa[0] + (pb[0] - pa[0]) * t
            py = pa[1] + (pb[1] - pa[1]) * t
            amounts = (wide_cm if before else base_cm,
                       wide_cm if after else base_cm)
            images = tuple((px + nx * amount, py + ny * amount)
                           for amount in amounts)
            for image in images:
                if not _point_in_polygon_2d(image, pts2, tolerance_cm):
                    raise DatError('輪郭のオフセットが翼型の内側に収まりません。'
                                   'オフセット量を確認してください。')
            # The step link runs from the main outline to the NEARER
            # image only: the step segment of the offset outline
            # already covers near-to-far, and extending the link to
            # the far image would duplicate that part collinearly
            # (Issue #40).
            near = images[0] if amounts[0] <= amounts[1] else images[1]
            edge_flips.append((t, images[0], images[1], (px, py),
                               is_boundary, near))
        if edge_flips:
            flips[(a, b)] = edge_flips
    aug2, aug3, aug_full, aug_tip = [], [], [], []
    link_candidates = []
    for i in range(work_count):
        if i in vertex_steps:
            # Step at the vertex itself (Issue #41): both amount
            # images along the vertex bisector, the vertex-amount
            # image being moved[i] itself.
            amount = vertex_amount(i)
            built = []
            for step_amount in vertex_steps[i]:
                image = tuple(
                    v + (m - v) * step_amount / amount
                    for v, m in zip(pts2[i], moved[i]))
                aug2.append(image)
                coords = list(points[i])
                coords[chord_axis], coords[plane_axis] = image
                aug3.append(tuple(coords))
                built.append(tuple(coords))
                aug_full.append(moved_full[i])
                aug_tip.append(False)
            near = built[0] if vertex_steps[i][0] <= vertex_steps[i][1] \
                else built[1]
            link_candidates.append((tuple(points[i]), near,
                                    built[0], built[1]))
        else:
            aug2.append(moved[i])
            coords = list(points[i])
            coords[chord_axis], coords[plane_axis] = moved[i]
            aug3.append(tuple(coords))
            aug_full.append(moved_full[i])
            aug_tip.append(False)
        nxt = (i + 1) % work_count
        if (i, nxt) not in flips:
            continue
        for (t, img_before, img_after, base2, is_boundary,
             near2) in flips[(i, nxt)]:
            built = []
            for image in (img_before, img_after):
                aug2.append(image)
                coords = [x + (y - x) * t
                          for x, y in zip(points[i], points[nxt])]
                coords[chord_axis], coords[plane_axis] = image
                aug3.append(tuple(coords))
                built.append(tuple(coords))
                aug_full.append(False)
                aug_tip.append(False)
            if is_boundary:
                base3 = [x + (y - x) * t
                         for x, y in zip(points[i], points[nxt])]
                base3[chord_axis], base3[plane_axis] = base2
                near3 = [x + (y - x) * t
                         for x, y in zip(points[i], points[nxt])]
                near3[chord_axis], near3[plane_axis] = near2
                link_candidates.append((tuple(base3), tuple(near3),
                                        built[0], built[1]))
    ring2, ring3 = list(aug2), list(aug3)
    ring_full, ring_tip = list(aug_full), list(aug_tip)
    if has_tip:
        # The offset trailing-edge point is the miter: the meeting
        # of the two tip segments' inward offset lines, so the
        # offset outline closes in a point like the main outline
        # (Issue #23). When the miter is unusable (near-parallel
        # segments, outside the outline, behind the moved
        # endpoints, or too close to the outline), fall back to
        # the midpoint of the two moved trailing-edge endpoints.
        # It is a ring point like the others until the extraction
        # below.
        tip2 = ((moved[0][0] + moved[source_count - 1][0]) / 2,
                (moved[0][1] + moved[source_count - 1][1]) / 2)

        def tip_segment_normal(a2, b2):
            ex, ey = b2[0] - a2[0], b2[1] - a2[1]
            length = math.hypot(ex, ey)
            if length <= tolerance_cm:
                return None
            ex, ey = ex / length, ey / length
            return (-ey, ex) if ccw else (ey, -ex)

        def chord_projection(point):
            return ((point[0] - leading2[0]) * chord_dir[0]
                    + (point[1] - leading2[1]) * chord_dir[1])

        def loop_distance(point):
            best = math.inf
            for k in range(len(outline2)):
                ax, ay = outline2[k]
                bx, by = outline2[(k + 1) % len(outline2)]
                ex, ey = bx - ax, by - ay
                length2 = ex * ex + ey * ey
                weight = 0.0 if length2 <= 0 else min(
                    1.0, max(0.0, ((point[0] - ax) * ex
                                   + (point[1] - ay) * ey) / length2))
                dist = math.hypot(point[0] - (ax + weight * ex),
                                  point[1] - (ay + weight * ey))
                if dist < best:
                    best = dist
            return best

        lower_end = pts2[source_count - 1]
        upper_end = pts2[0]
        n_low = tip_segment_normal(lower_end, trailing2)
        n_up = tip_segment_normal(trailing2, upper_end)
        if n_low is not None and n_up is not None:
            a1 = (lower_end[0] + n_low[0] * wide_cm,
                  lower_end[1] + n_low[1] * wide_cm)
            a2 = (trailing2[0] + n_low[0] * wide_cm,
                  trailing2[1] + n_low[1] * wide_cm)
            b1 = (trailing2[0] + n_up[0] * wide_cm,
                  trailing2[1] + n_up[1] * wide_cm)
            b2 = (upper_end[0] + n_up[0] * wide_cm,
                  upper_end[1] + n_up[1] * wide_cm)
            ex, ey = a2[0] - a1[0], a2[1] - a1[1]
            fx, fy = b2[0] - b1[0], b2[1] - b1[1]
            denominator = ex * fy - ey * fx
            if abs(denominator) > 1e-15:
                wx, wy = b1[0] - a1[0], b1[1] - a1[1]
                t = (wx * fy - wy * fx) / denominator
                candidate = (a1[0] + t * ex, a1[1] + t * ey)
                if (_point_in_polygon_2d(candidate, outline2,
                                         tolerance_cm)
                        and chord_projection(candidate)
                        >= max(chord_projection(moved[0]),
                               chord_projection(
                                   moved[source_count - 1])) - 1e-9
                        and loop_distance(candidate)
                        >= 0.9 * min(base_cm, wide_cm) - 1e-9):
                    tip2 = candidate
        ring2.append(tip2)
        coords = list(points[-1])
        coords[chord_axis], coords[plane_axis] = tip2
        ring3.append(tuple(coords))
        ring_full.append(False)
        ring_tip.append(True)

    def ring_area(ring):
        total = 0.0
        for i in range(len(ring)):
            x1, y1 = ring[i]
            x2, y2 = ring[(i + 1) % len(ring)]
            total += x1 * y2 - x2 * y1
        return total / 2

    def segment_crossing(a, b, c, d):
        ex, ey = b[0] - a[0], b[1] - a[1]
        fx, fy = d[0] - c[0], d[1] - c[1]
        denominator = ex * fy - ey * fx
        if abs(denominator) <= 1e-15:
            return None
        wx, wy = c[0] - a[0], c[1] - a[1]
        t = (wx * fy - wy * fx) / denominator
        u = (wx * ey - wy * ex) / denominator
        if not (1e-9 < t < 1 - 1e-9 and 1e-9 < u < 1 - 1e-9):
            return None
        return t, (a[0] + t * ex, a[1] + t * ey)

    # Trim the loop at its self-intersections, like a CAD offset:
    # each crossing splits the ring in two, and the part that keeps
    # the original winding (the larger one, when both do) survives.
    # Where the airfoil is thinner than twice the amount, the two
    # branches cross and the cut leaves their crossing as a sharp
    # point — a thin trailing edge no longer ends in a blunt wad of
    # centreline points — and a hairpin at the leading edge is cut
    # away instead of spiking toward the outline.
    for _ in range(50):
        n = len(ring2)
        if n < 4:
            break
        found = None
        for i in range(n):
            a, b = ring2[i], ring2[(i + 1) % n]
            for j in range(i + 2, n):
                if i == 0 and j == n - 1:
                    continue  # adjacent through the ring closure
                hit = segment_crossing(a, b, ring2[j],
                                       ring2[(j + 1) % n])
                if hit is not None:
                    found = (i, j, hit)
                    break
            if found is not None:
                break
        if found is None:
            break
        i, j, (t, cross2) = found
        p, q = ring3[i], ring3[(i + 1) % n]
        cross3 = tuple(x + t * (y - x) for x, y in zip(p, q))
        cross = (cross2, cross3, False, False)
        sub_a = [cross] + [(ring2[k], ring3[k], ring_full[k],
                            ring_tip[k]) for k in range(i + 1, j + 1)]
        sub_b = [cross] + [(ring2[k], ring3[k], ring_full[k],
                            ring_tip[k])
                           for k in list(range(j + 1, n))
                           + list(range(0, i + 1))]
        area_a = ring_area([item[0] for item in sub_a])
        area_b = ring_area([item[0] for item in sub_b])
        keep_a = (area_a > 0) == ccw
        keep_b = (area_b > 0) == ccw
        if keep_a and (not keep_b or abs(area_a) >= abs(area_b)):
            chosen = sub_a
        elif keep_b:
            chosen = sub_b
        else:
            chosen = None
        if chosen is None or len(chosen) < 3:
            raise DatError('輪郭のオフセットが翼型の内側に収まりません。'
                           'オフセット量を確認してください。')
        ring2 = [item[0] for item in chosen]
        ring3 = [item[1] for item in chosen]
        ring_full = [item[2] for item in chosen]
        ring_tip = [item[3] for item in chosen]
    def outline_distance(point):
        """Distance from a point to the original outline polyline."""
        best = math.inf
        for k in range(len(outline2)):
            ax, ay = outline2[k]
            bx, by = outline2[(k + 1) % len(outline2)]
            ex, ey = bx - ax, by - ay
            length2 = ex * ex + ey * ey
            weight = 0.0 if length2 <= 0 else min(
                1.0, max(0.0, ((point[0] - ax) * ex
                               + (point[1] - ay) * ey) / length2))
            dist = math.hypot(point[0] - (ax + weight * ex),
                              point[1] - (ay + weight * ey))
            if dist < best:
                best = dist
        return best

    # Every surviving point lies on an offset segment or is a vertex
    # image, so its distance to the outline is its amount (a vertex
    # image can be farther, never nearer, up to the small shortening
    # where a crossing's nearest outline point is a vertex). An
    # oversized offset that inverted the loop leaves a loop much
    # closer than the amount; reject it.
    min_amount = min(base_cm, wide_cm)
    final_area = ring_area(ring2)
    if (len(ring2) < 3 or final_area == 0 or (final_area > 0) != ccw
            or not any(ring_full)
            or any(not _point_in_polygon_2d(point, outline2, tolerance_cm)
                   for point in ring2)
            or (min_amount > 0 and any(
                outline_distance(point) < 0.9 * min_amount - 1e-9
                for point in ring2))):
        raise DatError('輪郭のオフセットが翼型の内側に収まりません。'
                       'オフセット量を確認してください。')

    def chord_projection(point):
        return ((point[0] - leading2[0]) * chord_dir[0]
                + (point[1] - leading2[1]) * chord_dir[1])

    def surviving_links(out3):
        final = set(out3)
        return tuple((base, near) for base, near, before3, after3
                     in link_candidates
                     if before3 in final and after3 in final)

    if has_tip:
        # The trailing-edge junction is the appended tip when it
        # survived trimming; when the end was trimmed, it is the
        # crossing the branches were cut at — the ring point farthest
        # along the chord.
        if any(ring_tip):
            junction = ring_tip.index(True)
        else:
            junction = max(range(len(ring2)),
                           key=lambda k: chord_projection(ring2[k]))
        order = [(junction + 1 + m) % len(ring2)
                 for m in range(len(ring2) - 1)]
        loop3 = [ring3[k] for k in order]
        out3 = loop3 + [ring3[junction]]
        count = len(loop3)
        out_edges = (tuple((m, m + 1) for m in range(count - 1))
                     + ((count - 1, count), (count, 0)))
        return tuple(out3), out_edges, count, surviving_links(out3)
    start = max(range(len(ring2)),
                key=lambda k: chord_projection(ring2[k]))
    order = [(start + m) % len(ring2) for m in range(len(ring2))]
    out3 = [ring3[k] for k in order]
    count = len(out3)
    out_edges = tuple((m, (m + 1) % count) for m in range(count))
    return tuple(out3), out_edges, count, surviving_links(out3)


# Contact tolerance shared by the feasible-interval computation
# and the interference warning (Issue #71): the feasible set is
# computed with the radius reduced by 1e-9 cm, so an adjusted
# centre sits at residual about -1e-9 cm; the warning threshold
# must clear that numerical margin while still reporting any
# interference beyond 1e-6 mm.
_CONTACT_TOLERANCE_CM = 1e-7


def _pipe_hole_feasible_intervals(points, edges, centre_x, radius_cm):
    """Exact y intervals where a pipe hole clears the outline.

    The centre x is fixed (Issues #60/#62); the feasible set is
    computed analytically -- scanline inside-intervals of the
    polygon at x = centre_x minus, for every outline segment, the
    y interval where the distance to that segment is below the
    radius -- so no scan step can miss a narrow feasible band
    (Issue #67) and the starting y is irrelevant (Issue #66).
    Interval endpoints are inclusive: contact with the outline
    (distance exactly the radius) counts as clearing, matching
    the interference warning's contact tolerance
    (_CONTACT_TOLERANCE_CM).
    """
    segments = [((points[i][0], points[i][1]),
                 (points[j][0], points[j][1])) for i, j in edges]
    # Inside intervals: even-odd scanline crossings at centre_x.
    crossings = []
    for (ax, ay), (bx, by) in segments:
        if (ax <= centre_x < bx) or (bx <= centre_x < ax):
            crossings.append(ay + (by - ay) * (centre_x - ax) / (bx - ax))
    crossings.sort()
    inside = [(crossings[i], crossings[i + 1])
              for i in range(0, len(crossings) - 1, 2)]
    if not inside:
        return []
    # Forbidden intervals: distance from (centre_x, y) to a segment
    # below the radius.  The closest point is an endpoint or the
    # interior projection; each case gives a y interval directly.
    forbidden = []
    radius = radius_cm - 1e-9
    for (ax, ay), (bx, by) in segments:
        ex, ey = bx - ax, by - ay
        squared = ex * ex + ey * ey
        for px, py, sign in ((ax, ay, -1.0), (bx, by, 1.0)):
            # Endpoint region: projection weight beyond the endpoint,
            # i.e. sign * ((centre_x-px)*ex + (y-py)*ey) >= 0 for b,
            # <= 0 for a; and distance to the endpoint below radius.
            dx = centre_x - px
            if abs(dx) >= radius:
                continue
            half = math.sqrt(radius * radius - dx * dx)
            low, high = py - half, py + half
            if squared and ey:
                boundary = py - dx * ex / ey
                if (sign * ey) > 0:
                    low = max(low, boundary)
                else:
                    high = min(high, boundary)
            elif squared and sign * dx * ex < 0:
                continue
            if low < high:
                forbidden.append((low, high))
        if not squared:
            continue
        # Interior region: distance to the supporting line below
        # the radius, with projection weight strictly inside.
        length = math.sqrt(squared)
        # cross(e, P-a)/length is linear in y: (ex*(y-ay) -
        # ey*(centre_x-ax)) / length.
        if ex:
            centre_line = ay + ey * (centre_x - ax) / ex
            half = radius * length / abs(ex)
            low, high = centre_line - half, centre_line + half
        elif abs(centre_x - ax) < radius:
            low, high = -math.inf, math.inf
        else:
            continue
        # 0 < weight < 1 as linear inequalities in y.
        if ey:
            y_at_a = ay - (centre_x - ax) * ex / ey
            y_at_b = by - (centre_x - bx) * ex / ey
            low = max(low, min(y_at_a, y_at_b))
            high = min(high, max(y_at_a, y_at_b))
        elif not ax < centre_x < bx and not bx < centre_x < ax:
            continue
        if low < high:
            forbidden.append((low, high))
    forbidden.sort()
    merged = []
    for low, high in forbidden:
        if merged and low <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], high))
        else:
            merged.append((low, high))
    feasible = []
    for low, high in inside:
        cursor = low
        for f_low, f_high in merged:
            if f_high <= cursor or f_low >= high:
                continue
            if f_low > cursor:
                feasible.append((cursor, min(f_low, high)))
            cursor = max(cursor, f_high)
            if cursor >= high:
                break
        if cursor < high:
            feasible.append((cursor, high))
        elif cursor == high == low:
            feasible.append((low, high))
    return [(low, high) for low, high in feasible if low <= high]


def _nearest_in_intervals(intervals, target):
    best = None
    for low, high in intervals:
        candidate = min(max(target, low), high)
        if best is None or abs(candidate - target) < abs(best - target):
            best = candidate
    return best


def _adjust_pipe_hole_y(points, edges, centre, radius_cm, tolerance_cm):
    """Move the pipe-hole centre in y until it clears the airfoil.

    It was decided that when the aluminium
    pipe hole intersects the airfoil, the y offset is adjusted with
    x fixed.  The nearest feasible y (see
    _pipe_hole_feasible_intervals) is chosen; when none exists the
    centre is returned unchanged and the interference warning
    (Issue #42) reports the overlap.  Returns (centre, adjusted).
    """
    intervals = _pipe_hole_feasible_intervals(
        points, edges, centre[0], radius_cm)
    best = _nearest_in_intervals(intervals, centre[1])
    if best is None or abs(best - centre[1]) <= 1e-12:
        return centre, False
    return (centre[0], best, centre[2]), True


def unified_pipe_hole_y(entries, tolerance_cm):
    """One y offset for a whole wing (Issue #62).

    entries is a sequence of (plan, specified_y_cm, radius_cm) for
    the ribs of one wing.  Returns the y offset nearest the first
    specified value at which every rib's pipe hole clears its
    airfoil, or None when no single y clears every rib.  Offsets
    are measured from each rib's leading-edge point, as in
    pipe_hole_offset_cm.
    """
    intervals = None
    for plan, _specified, radius_cm in entries:
        leading_y = plan.chord_line[0][1]
        runs = [(low - leading_y, high - leading_y)
                for low, high in _pipe_hole_feasible_intervals(
                    plan.points, plan.edges,
                    plan.pipe_hole_center[0], radius_cm)]
        if intervals is None:
            intervals = runs
        else:
            intervals = [(max(a, c), min(b, d))
                         for a, b in intervals for c, d in runs
                         if max(a, c) <= min(b, d)]
        if not intervals:
            return None
    return _nearest_in_intervals(intervals, entries[0][1])


def _interference_warnings(points, edges, offset_points, offset_edges,
                           notches, leading_edge_notch, spar_center,
                           spar_diameter_cm, pipe_center,
                           pipe_diameter_cm, chord_axis, tolerance_cm):
    """Warn (never reject) where holes and notches interfere.

    It was decided that interference is reported as a
    warning and execution continues (Issue #42): the spar hole may
    deliberately be moved for dihedral correction, so a hard error
    would block legitimate layouts. The reported figure is the
    minimum residual width min_i d(p, L_i) - r in mm; no fixed
    required width is imposed.
    """
    plane_axis = 1 if chord_axis == 0 else 0

    def plane(point):
        return (point[chord_axis], point[plane_axis])

    def segment_distance(point, a, b):
        ex, ey = b[0] - a[0], b[1] - a[1]
        squared = ex * ex + ey * ey
        weight = 0.0 if squared == 0 else max(0.0, min(
            1.0, ((point[0] - a[0]) * ex + (point[1] - a[1]) * ey)
            / squared))
        return math.hypot(point[0] - (a[0] + weight * ex),
                          point[1] - (a[1] + weight * ey))

    def loop_segments(loop_points, loop_edges):
        return [(plane(loop_points[i]), plane(loop_points[j]))
                for i, j in loop_edges]

    def quad_segments(quad):
        corners = [plane(point) for point in quad]
        return list(zip(corners, corners[1:] + corners[:1]))

    warnings = []
    outlines = [('主輪郭', points, loop_segments(points, edges))]
    if offset_points:
        outlines.append(('オフセット線', offset_points,
                         loop_segments(offset_points, offset_edges)))
    quad_sets = [(f'ストリンガー窪み{index + 1}', quad)
                 for index, quad in enumerate(notches)]
    if leading_edge_notch:
        quad_sets.append(('前縁ストリンガー穴', leading_edge_notch))
    circles = []
    if spar_center and spar_diameter_cm:
        circles.append(('桁穴', spar_center, spar_diameter_cm / 2))
    if pipe_center and pipe_diameter_cm:
        circles.append(('アルミパイプ穴', pipe_center,
                        pipe_diameter_cm / 2))
    for label, centre, radius in circles:
        centre2 = plane(centre)
        for outline_label, loop_points, segments in outlines:
            polygon = [plane(point) for point in loop_points]
            residual = min(segment_distance(centre2, a, b)
                           for a, b in segments) - radius
            if not _point_in_polygon_2d(centre2, polygon, tolerance_cm):
                warnings.append(
                    f'{label}の中心が{outline_label}の外にあります。')
            elif residual < -_CONTACT_TOLERANCE_CM:
                warnings.append(
                    f'{label}が{outline_label}と干渉しています'
                    f'（最小残存幅 {residual * 10:.2f} mm）。')
        for quad_label, quad in quad_sets:
            residual = min(segment_distance(centre2, a, b)
                           for a, b in quad_segments(quad)) - radius
            corners = [plane(point) for point in quad]
            if (_point_in_polygon_2d(centre2, corners, tolerance_cm)
                    or residual < -_CONTACT_TOLERANCE_CM):
                warnings.append(
                    f'{label}が{quad_label}と干渉しています'
                    f'（最小残存幅 {residual * 10:.2f} mm）。')
    if len(circles) == 2:
        (_, centre_a, radius_a), (_, centre_b, radius_b) = circles
        residual = (math.dist(plane(centre_a), plane(centre_b))
                    - radius_a - radius_b)
        if residual < -_CONTACT_TOLERANCE_CM:
            warnings.append(
                f'桁穴とアルミパイプ穴が干渉しています'
                f'（最小残存幅 {residual * 10:.2f} mm）。')

    def segments_cross(a, b, c, d):
        def orient(p, q, r):
            return ((q[0] - p[0]) * (r[1] - p[1])
                    - (q[1] - p[1]) * (r[0] - p[0]))

        def on_segment(p, q, r):
            return (min(p[0], r[0]) - 1e-12 <= q[0]
                    <= max(p[0], r[0]) + 1e-12
                    and min(p[1], r[1]) - 1e-12 <= q[1]
                    <= max(p[1], r[1]) + 1e-12)

        o1, o2 = orient(a, b, c), orient(a, b, d)
        o3, o4 = orient(c, d, a), orient(c, d, b)
        if ((o1 > 0) != (o2 > 0) and (o3 > 0) != (o4 > 0)
                and o1 and o2 and o3 and o4):
            return True
        return ((o1 == 0 and on_segment(a, c, b))
                or (o2 == 0 and on_segment(a, d, b))
                or (o3 == 0 and on_segment(c, a, d))
                or (o4 == 0 and on_segment(c, b, d)))

    for index, (label_a, quad_a) in enumerate(quad_sets):
        for label_b, quad_b in quad_sets[index + 1:]:
            crossed = any(segments_cross(a, b, c, d)
                          for a, b in quad_segments(quad_a)
                          for c, d in quad_segments(quad_b))
            contained = any(
                _point_in_polygon_2d(plane(point),
                                     [plane(p) for p in quad_b],
                                     tolerance_cm)
                for point in quad_a) or any(
                _point_in_polygon_2d(plane(point),
                                     [plane(p) for p in quad_a],
                                     tolerance_cm)
                for point in quad_b)
            if crossed or contained:
                warnings.append(f'{label_a}と{label_b}が干渉しています。')
    return tuple(warnings)


STRAIGHTEN_LIMIT_CM = 0.05


def _circle_point_on_chain(points, chain, apex_point, radius):
    """Exact point on a chain at Euclidean distance ``radius`` from the apex.

    ``chain`` is ordered leading edge -> apex.  Walking from the apex
    toward the leading edge, the distance grows; the first segment that
    straddles the radius gives the intersection.  Returns the point and
    the chain position of the segment's apex-side vertex.  Mirrors
    wing_dxf.dat_master._circle_point (Issue #56).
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
                return (near[0] + root * edge[0],
                        near[1] + root * edge[1]), position
    raise DatError('後縁補助線の距離が翼型輪郭に届きません。')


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


def _trailing_step_point(apex, surface_point, radius, step_cm, loop):
    """Point stepped ``step_cm`` inward from a surface point near the apex.

    The surface point sits at ``sqrt(trailing_distance**2 - step**2)``
    from the apex and the step is perpendicular to the apex direction,
    so the endpoint lands exactly on the requested circle.  Of the two
    perpendicular candidates the inward one -- toward the chord, and
    inside the outline loop -- is the endpoint.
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
    raise DatError('後縁の段の位置を決められません'
                   '（後縁付近の翼厚が不足しています）。')


def _trailing_vertices(points, apex_index, trailing_radius, step_cm=None):
    """Insert the trailing-guide endpoints and straighten the aft runs.

    Returns ``(points, upper_vertex, lower_vertex, straightened_mm)``.
    Each endpoint is first computed exactly on its surface chain.  With
    ``step_cm`` (the base offset) the surface point is taken at
    ``sqrt(trailing_radius**2 - step_cm**2)`` from the apex and the
    endpoint is stepped that far inside it, so the endpoint lies
    exactly ``trailing_radius`` from the apex and the outline runs
    surface point -> endpoint -> apex.  The runs from the endpoints to
    the apex are replaced by straight segments only when the dropped
    points stay within STRAIGHTEN_LIMIT_CM of them; otherwise every
    point is kept and the endpoints fall back to the apex-adjacent
    vertices.  Mirrors wing_dxf.dat_master._trailing_vertices
    (Issues #83/#56).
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
            raise DatError('後縁の段は後縁補助線の距離より小さくしてください。')
        surface_radius = math.sqrt(trailing_radius ** 2 - step_cm ** 2)
    else:
        surface_radius = trailing_radius
    exact = {}
    insertions = []
    for label, chain in (('upper', upper_chain), ('lower', lower_chain)):
        point, position = _circle_point_on_chain(
            points, chain, apex, surface_radius)
        near = points[chain[position]]
        far = points[chain[position - 1]]
        if math.dist(point, near) <= 1e-12 or math.dist(point, far) <= 1e-12:
            exact[label] = (near if math.dist(point, near)
                            <= math.dist(point, far) else far)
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
    stepped = {label: _trailing_step_point(apex, exact[label],
                                           surface_radius, step_cm, points)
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


def _forced_trailing(points, apex_index, radius, step_cm, straighten):
    """Trailing construction on ``points`` with a given decision.

    The endpoints are the stepped points of the shared construction;
    with ``straighten`` the chain vertices between each surface point
    and the apex are dropped, otherwise they are kept.  Returns
    (points, upper_index, lower_index, deviation).  Mirrors
    wing_dxf.dat_port._forced_trailing (Issue #56).
    """
    apex = points[apex_index]
    count = len(points)
    surface_radius = math.sqrt(radius ** 2 - step_cm ** 2)
    sides = []
    for chain in (list(range(0, apex_index + 1)),
                  [0] + list(range(count - 1, apex_index - 1, -1))):
        surface, position = _circle_point_on_chain(
            points, chain, apex, surface_radius)
        endpoint = _trailing_step_point(apex, surface, surface_radius,
                                        step_cm, points)
        beyond = [points[chain[k]] for k in range(position - 1, -1, -1)]
        if straighten:
            sides.append([endpoint, surface] + beyond)
        else:
            between = [points[chain[k]]
                       for k in range(len(chain) - 2, position - 1, -1)]
            sides.append(between + [endpoint, surface] + beyond)
    loop = ([apex] + sides[0] + sides[1][::-1][1:])
    return loop, 1, len(loop) - 1, None


def _canonical_loop(points):
    """Clean vertex loop: drop consecutive duplicates, start at the
    vertex nearest the leading edge, counter-clockwise."""
    cleaned = []
    for point in points:
        if not cleaned or point != cleaned[-1]:
            cleaned.append(point)
    if len(cleaned) > 1 and cleaned[0] == cleaned[-1]:
        cleaned.pop()
    start = min(range(len(cleaned)),
                key=lambda i: math.dist(cleaned[i], (0., 0.)))
    cleaned = cleaned[start:] + cleaned[:start]
    area = sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2)
               in zip(cleaned, cleaned[1:] + cleaned[:1])) / 2.
    if area < 0.:
        cleaned = [cleaned[0]] + cleaned[1:][::-1]
    return cleaned


def _ordered_loop(points, edges):
    """The outline as an ordered list of points, or None when the
    edges do not form a single closed loop."""
    adjacency = {}
    for a, b in edges:
        adjacency.setdefault(a, []).append(b)
        adjacency.setdefault(b, []).append(a)
    if not adjacency or any(len(n) != 2 for n in adjacency.values()):
        return None
    order = [edges[0][0]]
    previous, current = None, order[0]
    while True:
        following = [n for n in adjacency[current] if n != previous]
        if not following:
            break
        previous, current = current, following[0]
        if current == order[0]:
            break
        order.append(current)
    if len(order) != len(adjacency):
        return None
    return [points[i] for i in order]


def _ray_hit_loop(origin, direction, loop):
    """Nearest intersection of a ray with a closed loop, or None."""
    best = None
    count = len(loop)
    for i in range(count):
        a, b = loop[i], loop[(i + 1) % count]
        vx, vy = b[0] - a[0], b[1] - a[1]
        denom = direction[0] * vy - direction[1] * vx
        if abs(denom) < 1e-15:
            continue
        wx, wy = a[0] - origin[0], a[1] - origin[1]
        t = (wx * vy - wy * vx) / denom
        u = (wx * direction[1] - wy * direction[0]) / denom
        if t > 1e-9 and -1e-9 <= u <= 1. + 1e-9:
            if best is None or t < best[0]:
                best = (t, (origin[0] + t * direction[0],
                            origin[1] + t * direction[1]))
    return None if best is None else best[1]


def _match_loop_order(new_points, original_points, chord_axis):
    """Rotate/reverse a rebuilt loop to the original loop's order.

    The plan's point order is part of its contract (source order for
    the main outline); the trailing construction rebuilds the loop in
    canonical order, so restore the original orientation and start
    vertex (nearest surviving vertex when the start was dropped).
    """
    plane_axis = 1 if chord_axis == 0 else 0

    def area(points):
        return sum(a[chord_axis] * b[plane_axis]
                   - b[chord_axis] * a[plane_axis]
                   for a, b in zip(points, points[1:] + points[:1]))

    points = list(new_points)
    if (area(points) < 0) != (area(original_points) < 0):
        points = [points[0]] + points[1:][::-1]
    start = min(range(len(points)),
                key=lambda i: math.dist(points[i], original_points[0]))
    return tuple(points[start:] + points[:start])


def _apply_trailing_construction(final_points, final_edges, offset_points,
                                 offset_edges, offset_step_links, leading,
                                 trailing, direction, chord_axis,
                                 trailing_radius_cm, step_cm, te_radius_cm,
                                 tolerance_cm=TOLERANCE_CM):
    """Trailing straightening with the step (Issue #56).

    Mirrors wing_dxf.master_dxf.records_from_plan: the construction
    runs in the canonical frame (leading edge at the origin, chord on
    the +x axis) on the offset outline -- or the main outline when no
    offset is drawn -- with the straightening decision judged on the
    outer (main) surface.  The trailing connection to the outer frame
    is the extension of the step, replacing the trailing-radius
    boundary step links; without a step the existing links stay.
    """
    chord_vec = _subtract(trailing, leading)
    chord_length = math.hypot(*chord_vec)
    chord_dir = tuple(value / chord_length for value in chord_vec)
    # The construction is two-dimensional; a warped (non-planar)
    # outline would silently lose its out-of-plane component
    # (Issue #64), so reject it explicitly instead.  A constant
    # out-of-plane offset is carried by the leading point.
    normal = (chord_dir[1] * direction[2] - chord_dir[2] * direction[1],
              chord_dir[2] * direction[0] - chord_dir[0] * direction[2],
              chord_dir[0] * direction[1] - chord_dir[1] * direction[0])
    out_of_plane = [_dot(_subtract(point, leading), normal)
                    for point in list(final_points)
                    + list(offset_points or ())]
    # The caller's tolerance bounds the projection error
    # (Issue #72): a stricter tolerance_cm rejects outlines whose
    # out-of-plane variation the default would have absorbed.
    if out_of_plane and (max(out_of_plane) - min(out_of_plane)
                         > tolerance_cm):
        raise DatError(
            '後縁処理は平面内の輪郭にのみ対応しています。'
            '面外方向の座標が変化するXYZデータでは、'
            '形状を平面へ投影せず中止します。')

    def transform(point):
        delta = _subtract(point, leading)
        return (_dot(delta, chord_dir), _dot(delta, direction))

    def inverse(point):
        return tuple(leading[i] + point[0] * chord_dir[i]
                     + point[1] * direction[i] for i in range(3))

    def loop_edges(count):
        return tuple((i, (i + 1) % count) for i in range(count))

    # The main outline's stored order is the loop order (the closure
    # edge itself is not stored); the offset outline is ordered by
    # walking its edges, as in wing_dxf.dat_port._offset_loop.
    main_ordered = list(final_points)
    main_loop = _canonical_loop([transform(point)
                                 for point in main_ordered])
    if offset_points:
        offset_ordered = _ordered_loop(offset_points, offset_edges)
        if offset_ordered is None:
            return (final_points, final_edges, offset_points,
                    offset_edges, offset_step_links)
        points = _canonical_loop([transform(point)
                                  for point in offset_ordered])
        apex_index = max(range(len(points)), key=lambda i: points[i][0])
        main_apex = max(range(len(main_loop)),
                        key=lambda i: main_loop[i][0])
        _, _, _, decision = _trailing_vertices(
            main_loop, main_apex, trailing_radius_cm, step_cm)
        points, upper_vertex, lower_vertex, _ = _forced_trailing(
            points, apex_index, trailing_radius_cm, step_cm,
            decision is not None)
        trailing_links = []
        if step_cm:
            count = len(points)
            for vertex in (upper_vertex, lower_vertex):
                endpoint = points[vertex]
                surface = None
                for neighbour in (points[(vertex - 1) % count],
                                  points[(vertex + 1) % count]):
                    if abs(math.dist(endpoint, neighbour)
                           - step_cm) < 1e-9:
                        surface = neighbour
                if surface is None:
                    trailing_links = []
                    break
                ray_direction = ((surface[0] - endpoint[0]) / step_cm,
                                 (surface[1] - endpoint[1]) / step_cm)
                hit = _ray_hit_loop(surface, ray_direction, main_loop)
                if hit is None:
                    trailing_links = []
                    break
                trailing_links.append((inverse(hit), inverse(surface)))
        new_offset = _match_loop_order(
            [inverse(point) for point in points], offset_ordered,
            chord_axis)
        links = list(offset_step_links)
        if len(trailing_links) == 2 and te_radius_cm:
            links = [link for link in links
                     if not any(abs(math.dist(point, trailing)
                                    - te_radius_cm) < 0.01
                                for point in link)]
            links.extend(trailing_links)
        return (final_points, final_edges, new_offset,
                loop_edges(len(new_offset)), tuple(links))
    points = main_loop
    apex_index = max(range(len(points)), key=lambda i: points[i][0])
    points, _, _, _ = _trailing_vertices(
        points, apex_index, trailing_radius_cm, step_cm)
    new_final = _match_loop_order(
        [inverse(point) for point in points], main_ordered, chord_axis)
    return (new_final, loop_edges(len(new_final)), offset_points,
            offset_edges, offset_step_links)


def prepare_chord_import(data, *, target_chord_cm, tolerance_cm,
                         closure_mode, angle_of_attack_deg,
                         outline_offset_lower_ratio,
                         outline_offset_upper_ratio,
                         outline_offset_te_radius_cm,
                         offset_step_clearance_cm,
                         trailing_distance_cm,
                         chord_axis=0, spar_hole_ratio=None,
                         spar_hole_offset_cm=None,
                         spar_hole_chord_offset_cm=None,
                         stringer_ratios=None, stringer_side_cm=None,
                         stringer_surfaces=None,
                         leading_edge_width_cm=None,
                         leading_edge_length_cm=None,
                         outline_offset_base_cm=None,
                         outline_offset_wide_cm=None,
                         outline_offset_notch_side_cm=None,
                         pipe_hole_offset_cm=None,
                         pipe_hole_diameter_cm=None,
                         spar_hole_diameter_cm=None,
                         pipe_hole_adjust=True):
    """Extend in DAT coordinates, then uniformly scale to the FINAL axis span.

    The caller explicitly selects X/Y/Z as the chord direction (X by default).
    No leading-edge point or arbitrary 3D chord direction is inferred.
    The trailing-edge extension has no length limit; its lengths are still
    computed in the FINAL physical geometry and reported in the plan.
    With closure_mode='loft' the sampled Hermite closure points are part
    of the geometry before scaling, so the outward bulge of the curve is
    included in the span that is matched to the target chord.
    When spar_hole_ratio is given, the chord line and the spar-hole centre
    are computed on the final (rotated) points; see _spar_hole. When
    pipe_hole_offset_cm is given as an (x, y) pair, the
    aluminium-pipe hole centre is the leading-edge point plus that
    offset along the FIXED sketch axes (Issue #58; originally on
    the chord line, Issue #39), so at nonzero angle of attack the
    centre moves relative to the airfoil; its diameter travels
    with the drawing call, like the spar hole's.
    When stringer_ratios is given, the perpendicular segment for each
    ratio is computed on the same final points and the plan also carries
    the chord line; see _stringer_segments. Each ratio's surface is
    'upper' (the default), 'lower', or 'both', given by the parallel
    stringer_surfaces. For each mark the corner quadruple of the
    square notch of side stringer_side_cm is computed; the outline
    itself is NOT cut (Issue #35) — the plan carries the quadruples
    and the drawing layer adds the squares' three inner sides; see
    _stringer_notches.
    When angle_of_attack_deg is nonzero, the scaled points are rotated in
    the chord plane about the leading-edge point (see
    _rotate_for_angle_of_attack). The target chord is the span BEFORE
    rotation; rotation preserves it as a length, while the axis span of
    the rotated points is its projection and is therefore smaller.
    When outline_offset_base_cm is given, an additional outline offset
    inward from the scaled outline is computed (see _offset_outline)
    and carried in the plan as offset_points / offset_edges, so the
    result is a double outline. The main outline keeps the target
    chord and the spar hole is computed on it; the stringer notches
    and the leading-edge notch are placed on the offset outline when
    one is drawn (their positions stay defined on the main outline's
    chord line), and on the main outline otherwise.
    """
    _validate_options(closure_mode, tolerance_cm)
    if not math.isfinite(target_chord_cm) or target_chord_cm <= tolerance_cm:
        raise DatError('仕上がり翼弦長はFusionの点許容差より大きい正の有限値にしてください。')
    if type(chord_axis) is not int or chord_axis not in (0, 1, 2):
        raise DatError('翼弦方向はX・Y・Zのいずれかを指定してください。')
    if (not math.isfinite(angle_of_attack_deg)
            or not -90.0 < angle_of_attack_deg < 90.0):
        raise DatError('迎角は-90度より大きく90度より小さい有限値にしてください。')
    if angle_of_attack_deg != 0.0 and chord_axis == 2:
        raise DatError('迎角は翼弦方向がX方向またはY方向の場合に指定できます。')
    if spar_hole_ratio is not None:
        if (not math.isfinite(spar_hole_ratio)
                or not 0.0 < spar_hole_ratio < 1.0):
            raise DatError('桁穴位置は0より大きく1より小さい割合で指定してください。')
        if chord_axis == 2:
            raise DatError('桁穴は翼弦方向がX方向またはY方向の場合に指定できます。')
    if spar_hole_ratio is not None and (
            spar_hole_offset_cm is None
            or not math.isfinite(spar_hole_offset_cm)
            or spar_hole_chord_offset_cm is None
            or not math.isfinite(spar_hole_chord_offset_cm)):
        raise DatError('桁穴のオフセットは有限値で指定してください。')
    if trailing_distance_cm is not None and (
            not math.isfinite(trailing_distance_cm)
            or trailing_distance_cm <= 0):
        raise DatError('後縁補助線の距離は正の有限値で指定してください。')
    if spar_hole_diameter_cm is not None and (
            not math.isfinite(spar_hole_diameter_cm)
            or spar_hole_diameter_cm <= 0):
        raise DatError('桁穴の直径は正の有限値で指定してください。')
    if (pipe_hole_offset_cm is None) != (pipe_hole_diameter_cm is None):
        raise DatError('アルミパイプ穴の位置と直径は両方指定してください。')
    if pipe_hole_offset_cm is not None:
        if (len(pipe_hole_offset_cm) != 2
                or not all(math.isfinite(v) for v in pipe_hole_offset_cm)
                or not math.isfinite(pipe_hole_diameter_cm)
                or pipe_hole_diameter_cm <= 0):
            raise DatError('アルミパイプ穴の位置は有限値、直径は正の有限値で指定してください。')
        if chord_axis == 2:
            raise DatError('アルミパイプ穴は翼弦方向がX方向またはY方向の場合に指定できます。')
    if (outline_offset_base_cm is None) != (outline_offset_wide_cm is None):
        raise DatError('輪郭オフセットの基本量と拡大量は両方指定してください。')
    if outline_offset_base_cm is not None:
        if (not math.isfinite(outline_offset_base_cm)
                or outline_offset_base_cm <= 0
                or not math.isfinite(outline_offset_wide_cm)
                or outline_offset_wide_cm <= 0):
            raise DatError('輪郭オフセットの量は正の有限値で指定してください。')
        if (not math.isfinite(outline_offset_lower_ratio)
                or not 0.0 < outline_offset_lower_ratio < 1.0
                or not math.isfinite(outline_offset_upper_ratio)
                or not 0.0 < outline_offset_upper_ratio < 1.0):
            raise DatError('輪郭オフセットの領域境界は0より大きく1より小さい割合で指定してください。')
        if (not math.isfinite(outline_offset_te_radius_cm)
                or outline_offset_te_radius_cm < 0):
            raise DatError('輪郭オフセットの後縁側の範囲は0以上の有限値で指定してください。')
        if (outline_offset_notch_side_cm is not None
                and (not math.isfinite(outline_offset_notch_side_cm)
                     or outline_offset_notch_side_cm <= 0)):
            raise DatError('輪郭オフセットの段差位置の基準となるストリンガーの一辺は'
                           '正の有限値で指定してください。')
        if chord_axis == 2:
            raise DatError('輪郭オフセットは翼弦方向がX方向またはY方向の場合に指定できます。')
    if (leading_edge_width_cm is None) != (leading_edge_length_cm is None):
        raise DatError('前縁ストリンガー用穴の短辺と長辺は両方指定してください。')
    if leading_edge_width_cm is not None:
        if (not math.isfinite(leading_edge_width_cm)
                or leading_edge_width_cm <= 0
                or not math.isfinite(leading_edge_length_cm)
                or leading_edge_length_cm <= 0):
            raise DatError('前縁ストリンガー用穴の短辺と長辺は正の有限値で指定してください。')
        if stringer_ratios is None:
            raise DatError('前縁ストリンガー用穴はストリンガーの窪みと併せて指定してください。')
    if stringer_ratios is not None:
        stringer_ratios = tuple(stringer_ratios)
        if (not stringer_ratios
                or any(not math.isfinite(ratio)
                       or not 0.0 < ratio < 1.0
                       for ratio in stringer_ratios)):
            raise DatError('ストリンガー位置は0より大きく1より小さい割合で指定してください。')
        if chord_axis == 2:
            raise DatError('ストリンガーの窪みは翼弦方向がX方向またはY方向の場合に指定できます。')
        if (stringer_side_cm is None or not math.isfinite(stringer_side_cm)
                or stringer_side_cm <= 0):
            raise DatError('ストリンガーの一辺は正の有限値で指定してください。')
        if stringer_surfaces is not None:
            stringer_surfaces = tuple(stringer_surfaces)
            if (len(stringer_surfaces) != len(stringer_ratios)
                    or any(surface not in ('upper', 'lower', 'both')
                           for surface in stringer_surfaces)):
                raise DatError('ストリンガーの配置面は位置と同じ数だけ、'
                               '上面・下面・両面のいずれかで指定してください。')
    raw_span = _axis_span(data.points, chord_axis)
    if not math.isfinite(raw_span) or raw_span <= 0:
        raise DatError('指定した翼弦方向に座標の幅がありません。翼弦方向を確認してください。')
    # An extension can only increase this axis span. This initial tolerance is
    # therefore conservative; all tolerances are checked again after scaling.
    nominal_scale = target_chord_cm / raw_span
    if not math.isfinite(nominal_scale) or nominal_scale <= 0:
        raise DatError('翼弦長から計算した倍率が数値範囲を超えています。')
    raw_tolerance = tolerance_cm / nominal_scale
    if not math.isfinite(raw_tolerance) or raw_tolerance <= 0:
        raise DatError('DAT座標系での許容差が数値範囲を超えています。')
    raw = _build_geometry(data, data.points, closure_mode, raw_tolerance)
    extended_span = _axis_span(raw.points, chord_axis)
    if not math.isfinite(extended_span) or extended_span <= 0:
        raise DatError('延長後の翼弦方向の幅を計算できません。')
    scale = target_chord_cm / extended_span
    if not math.isfinite(scale) or scale <= 0:
        raise DatError('延長後の拡大・縮小倍率が数値範囲を超えています。')
    points = tuple(tuple(value * scale for value in point) for point in raw.points)
    if not all(math.isfinite(value) for point in points for value in point):
        raise DatError('拡大・縮小後の座標が数値範囲を超えています。')
    _validate_edges(points, raw.edges, data.line_numbers, tolerance_cm)
    source = points[:len(data.points)]
    if source[0] != source[-1] and math.dist(source[0], source[-1]) <= tolerance_cm:
        raise DatError('拡大・縮小後の先頭と末尾が異なる座標ですがFusionの許容差内です。')
    tip, lengths = (), ()
    if raw.tip:
        tip = points[-1]
        candidate, _ = _sharp_tip(source, tolerance_cm)
        if math.dist(tip, candidate) > tolerance_cm:
            raise DatError('拡大・縮小後の後縁頂点が延長線の交点から許容差を超えて変化しました。')
        lengths = (math.dist(source[0], tip), math.dist(source[-1], tip))
    if abs(_axis_span(points, chord_axis) - target_chord_cm) > tolerance_cm:
        raise DatError('拡大・縮小後の翼弦長を指定値に合わせられません。座標の桁数を確認してください。')
    outline_offset = ()
    offset_points, offset_edges = (), ()
    offset_step_links = ()
    offset_loop_count = len(data.points)
    if outline_offset_base_cm is not None:
        # The offset outline is an additional polyline inside the main
        # outline ; the main outline
        # itself is not moved, so the offset points are computed on the
        # plain scaled outline and rotated about the main outline's
        # leading-edge point below.
        notch_side = (outline_offset_notch_side_cm
                      if outline_offset_notch_side_cm is not None
                      else stringer_side_cm)
        (offset_points, offset_edges, offset_loop_count,
         offset_step_links) = _offset_outline(
            points, raw.edges, len(data.points), bool(raw.tip), chord_axis,
            outline_offset_base_cm, outline_offset_wide_cm,
            outline_offset_lower_ratio, outline_offset_upper_ratio,
            outline_offset_te_radius_cm, tolerance_cm,
            notch_side_cm=notch_side,
            step_clearance_cm=offset_step_clearance_cm)
        outline_offset = (outline_offset_base_cm, outline_offset_wide_cm)
    # The leading-edge indices are taken before the rotation: the
    # rotation is rigid and preserves the point order, while a fresh
    # smallest-coordinate search on the rotated points can land on a
    # neighbour of the nose.
    main_le_index = min(range(len(data.points)),
                        key=lambda i: points[i][chord_axis])
    offset_le_index = None
    if offset_points:
        offset_le_index = min(range(offset_loop_count),
                              key=lambda i: offset_points[i][chord_axis])
    if offset_points:
        centre = min(points[:len(data.points)],
                     key=lambda point: point[chord_axis])
        offset_points = _rotate_for_angle_of_attack(
            offset_points, offset_loop_count, angle_of_attack_deg,
            chord_axis, centre=centre)
        if offset_step_links:
            flat = tuple(point for link in offset_step_links
                         for point in link)
            rotated = _rotate_for_angle_of_attack(
                flat, len(flat), angle_of_attack_deg, chord_axis,
                centre=centre)
            offset_step_links = tuple(zip(rotated[::2], rotated[1::2]))
    points = _rotate_for_angle_of_attack(points, len(data.points),
                                         angle_of_attack_deg, chord_axis)
    if raw.tip:
        tip = points[-1]
    chord_line, spar_center, spar_perpendicular = (), (), ()
    stringer_segments, notches = (), ()
    leading_edge_notch = ()
    leading_edge_links = ()
    final_points, final_edges = points, raw.edges
    if spar_hole_ratio is not None:
        chord_line, spar_center, spar_perpendicular = _spar_hole(
            points, raw.edges, len(data.points), bool(raw.tip), chord_axis,
            spar_hole_ratio, spar_hole_offset_cm,
            spar_hole_chord_offset_cm, leading_index=main_le_index)
    pipe_center = ()
    pipe_note = None
    if pipe_hole_offset_cm is not None:
        (_, _, leading, trailing, chord_vec,
         _) = _chord_frame(points, len(data.points), bool(raw.tip),
                           chord_axis, main_le_index)
        # Fixed sketch axes (Issue #58): the offset does not rotate
        # with the chord, so the centre is the (rotated) leading
        # point plus the absolute x/y offset.
        pipe_center = (leading[0] + pipe_hole_offset_cm[0],
                       leading[1] + pipe_hole_offset_cm[1],
                       leading[2])
        pipe_center, pipe_adjusted = (
            _adjust_pipe_hole_y(points, raw.edges, pipe_center,
                                pipe_hole_diameter_cm / 2,
                                tolerance_cm)
            if pipe_hole_adjust else (pipe_center, False))
        if pipe_adjusted:
            effective_offset = (pipe_hole_offset_cm[0],
                                pipe_center[1] - leading[1])
            pipe_note = (
                'アルミパイプ穴が翼型と交差する位置にあるため、'
                f'yオフセットを{pipe_hole_offset_cm[1] * 10:.2f} mmから'
                f'{effective_offset[1] * 10:.2f} mmへ変更しました。')
            pipe_hole_offset_cm = effective_offset
        if not chord_line:
            chord_line = (leading, trailing)
    if stringer_ratios:
        surfaces = (stringer_surfaces if stringer_surfaces is not None
                    else ('upper',) * len(stringer_ratios))
        # The stringers are placed on the offset outline when one is
        # drawn ; their positions stay defined on the
        # main outline's chord line, whose frame is passed along.
        target_points, target_edges = points, raw.edges
        target_count = len(data.points)
        frame = None
        if offset_points:
            target_points, target_edges = offset_points, offset_edges
            target_count = offset_loop_count
            (_, _, main_leading, main_trailing,
             main_chord_vec, main_direction) = _chord_frame(
                points, len(data.points), bool(raw.tip), chord_axis,
                main_le_index)
            frame = (main_leading, main_trailing, main_chord_vec,
                     main_direction)
        (stringer_line, stringer_segments, stringer_jobs,
         le_index, plane_axis) = _stringer_segments(
            target_points, target_edges, target_count, bool(raw.tip),
            chord_axis, stringer_ratios, surfaces, frame=frame,
            leading_index=(offset_le_index if offset_points
                           else main_le_index))
        if not chord_line:
            chord_line = stringer_line
        # The notches are not cut into the target outline (Issue
        # #35): the outline keeps the original airfoil shape and
        # only the notch squares' three inner sides are drawn, from
        # the corner quadruples returned here.
        target_points, target_edges, notches = _stringer_notches(
            target_points, target_edges, target_count, le_index,
            plane_axis, stringer_jobs, stringer_side_cm, chord_axis,
            tolerance_cm, splice=False)
        if leading_edge_width_cm is not None:
            # The leading-edge slot follows the stringers: it is
            # placed on the same outline, centred on that outline's
            # own leading-edge point, without cutting it (Issue #38).
            frame_points = points if frame is None else offset_points
            (plane_axis2, _, leading, trailing,
             chord_vec, direction) = _chord_frame(
                frame_points, target_count, bool(raw.tip), chord_axis,
                offset_le_index if frame is not None else main_le_index)
            chord_length = math.hypot(*chord_vec)
            chord_dir = tuple(value / chord_length for value in chord_vec)
            outline_count = (len(target_points)
                             - (len(frame_points) - target_count))
            (target_points, target_edges,
             leading_edge_notch) = _leading_edge_notch(
                target_points, target_edges, outline_count, leading,
                chord_dir, direction, leading_edge_width_cm,
                leading_edge_length_cm, chord_axis, plane_axis,
                tolerance_cm, polygon_points=frame_points)
            if frame is not None:
                # The slot sits on the offset (inner) outline;
                # connect it to the outer frame along its walls.
                leading_edge_links = _leading_edge_links(
                    leading_edge_notch, points, chord_dir, chord_axis,
                    plane_axis2)
        if frame is None:
            final_points, final_edges = target_points, target_edges
        else:
            offset_points, offset_edges = target_points, target_edges
    if (chord_axis != 2 and raw.closed
            and trailing_distance_cm is not None
            and target_chord_cm > trailing_distance_cm):
        # Trailing straightening with the step (Issue #56), matching
        # the 翼DXF master construction.  A chord no longer than the
        # trailing distance cannot carry the construction and keeps
        # the plain outline.
        (_, _, frame_leading, frame_trailing, _,
         frame_direction) = _chord_frame(
            points, len(data.points), bool(raw.tip), chord_axis,
            main_le_index)
        step_cm = (outline_offset_base_cm if offset_points else None)
        (final_points, final_edges, offset_points, offset_edges,
         offset_step_links) = _apply_trailing_construction(
            final_points, final_edges, offset_points, offset_edges,
            offset_step_links, frame_leading, frame_trailing,
            frame_direction, chord_axis, trailing_distance_cm, step_cm,
            outline_offset_te_radius_cm, tolerance_cm)
    if spar_center:
        # The spar hole centre becomes the origin (
        # Issue #18): the whole import is translated rigidly by the
        # centre, so every stored point set moves with it.
        shift = tuple(-value for value in spar_center)

        def moved(point):
            return tuple(value + delta
                         for value, delta in zip(point, shift))

        final_points = tuple(moved(point) for point in final_points)
        if tip:
            tip = moved(tip)
        chord_line = tuple(moved(point) for point in chord_line)
        spar_perpendicular = tuple(moved(point)
                                   for point in spar_perpendicular)
        stringer_segments = tuple((moved(foot), moved(hit))
                                  for foot, hit in stringer_segments)
        notches = tuple(tuple(moved(point) for point in quad)
                        for quad in notches)
        leading_edge_notch = tuple(moved(point)
                                   for point in leading_edge_notch)
        leading_edge_links = tuple((moved(a), moved(b))
                                   for a, b in leading_edge_links)
        if pipe_center:
            pipe_center = moved(pipe_center)
        if offset_points:
            offset_points = tuple(moved(point) for point in offset_points)
        offset_step_links = tuple((moved(a), moved(b))
                                  for a, b in offset_step_links)
        spar_center = moved(spar_center)
    warnings = ()
    if pipe_note:
        warnings = (pipe_note,)
    if chord_axis != 2:
        warnings = warnings + _interference_warnings(
            final_points, final_edges, offset_points, offset_edges,
            notches, leading_edge_notch, spar_center,
            spar_hole_diameter_cm, pipe_center, pipe_hole_diameter_cm,
            chord_axis, tolerance_cm)
    return ImportPlan(final_points, final_edges, raw.closed, closure_mode,
                      tip, lengths, target_chord_cm, chord_axis, scale,
                      angle_of_attack_deg, chord_line, spar_center,
                      spar_perpendicular, stringer_segments, notches,
                      leading_edge_notch, spar_hole_offset_cm,
                      outline_offset, offset_points, offset_edges,
                      spar_hole_chord_offset_cm=spar_hole_chord_offset_cm,
                      offset_step_links=offset_step_links,
                      leading_edge_links=leading_edge_links,
                      pipe_hole_center=pipe_center,
                      pipe_hole_offset_cm=(pipe_hole_offset_cm
                                           or ()),
                      warnings=warnings)
