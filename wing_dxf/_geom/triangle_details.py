"""Pure placement of an unscaled rib number and two triangle-balsa holes.

All coordinates are source-sketch cm. These are output-layout rules, never
outline-classification rules. Circle placement first tries the cross-section
radius + margin ahead of the rectangle, then analytic clearance events farther
forward. The upper hole is then shifted a specified distance toward the leading
edge, without moving other details. No grid, curve simplification, glyph scaling,
or automatic rotation is used. The caller provides measured rotated text bounds.
"""
import importlib.util
import math
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    '_triangle_details_balsa_geometry', Path(__file__).with_name('balsa_geometry.py'))
_g = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_g)



class TriangleDetailsError(ValueError):
    pass


def _require(condition, message):
    if not condition:
        raise TriangleDetailsError(message)


def _add(a, b):
    return tuple(x+y for x, y in zip(a, b))


def _mul(a, value):
    return tuple(x*value for x in a)


def _upper_direction(normal):
    direction = (-normal[1], normal[0], 0.)
    _require(abs(direction[1]) > 1e-6, '横断方向が水平に近いため穴の上側・下側を一意に配置できません。')
    return _mul(direction, -1.) if direction[1] < 0 else direction


def hole_center_bounds(polygon, layout, tolerance, *, radius_cm, margin_cm):
    """Necessary, not sufficient, space for the two requested circle centers.

    Clip the exact polygon by each center's transverse half-plane, then find
    its maximum leading projection from vertices and edge/plane intersections.
    A hole must also be radius + margin ahead of the entire rectangle. If the
    clipped polygon cannot reach that station, no later text/clearance search
    can place that hole. Passing these bounds does not establish a valid layout.
    """
    try:
        _g._tolerance(tolerance)
        polygon = _g._polygon(polygon, tolerance)
        _require(_g._number(radius_cm) and radius_cm > tolerance
                 and _g._number(margin_cm) and margin_cm >= 0
                 and math.isfinite(radius_cm+margin_cm), '穴の半径または余白が不正です。')
        apex = _g._point(layout['apex'], tolerance)
        normal = _g._point(layout['normal'], tolerance)
        _require(abs(math.dist(normal, (0., 0., 0.))-1.) <= tolerance,
                 '前縁方向が単位ベクトルではありません。')
        direction = _upper_direction(normal)
        rectangle = _g._polygon(layout['rectangle'], tolerance)
        _require(len(rectangle) == 4, '指定された長方形の頂点が4点ではありません。')
        station = max(_g._dot(_g._sub(p, apex), normal) for p in rectangle)+radius_cm+margin_cm
        projected = [(_g._dot(_g._sub(p, apex), normal),
                      _g._dot(_g._sub(p, apex), direction)) for p in polygon]
        maxima = {}
        for side, sign in (('upper', 1.), ('lower', -1.)):
            # Match _holes' tolerance-inclusive side test; this superset must
            # never reject a center that the full placement routine accepts.
            threshold = radius_cm-tolerance
            values = [s for s, t in projected if sign*t >= threshold]
            for (s, t), (other_s, other_t) in zip(projected, projected[1:]+projected[:1]):
                first, second = sign*t-threshold, sign*other_t-threshold
                if first*second < 0:
                    values.append(s+first/(first-second)*(other_s-s))
            maxima[side] = max(values) if values else None
        return dict(possible=all(value is not None and value >= station-tolerance
                                 for value in maxima.values()),
                    required_station_cm=station, maximum_station_cm=maxima,
                    radius_cm=radius_cm, margin_cm=margin_cm)
    except _g.BalsaGeometryError as error:
        raise TriangleDetailsError(str(error)) from error


def _box(bounds, margin=0.):
    x0, y0, x1, y1 = bounds
    return [(x0-margin, y0-margin, 0.), (x1+margin, y0-margin, 0.),
            (x1+margin, y1+margin, 0.), (x0-margin, y1+margin, 0.)]


def _overlap(first, second, tolerance):
    """Interior overlap of two rectangles; mere boundary contact is allowed."""
    for polygon, other in ((first, second), (second, first)):
        center = tuple(sum(p[k] for p in polygon)/len(polygon) for k in range(3))
        if any(_g._location(p, other, tolerance) == 1 for p in polygon+[center]):
            return True
        for a, b in _g._edges(polygon):
            cuts = [0., 1.]
            for c, d in _g._edges(other):
                cuts.extend(_g._contacts(a, b, c, d, tolerance))
            cuts = sorted(set(cuts))
            if any(_g._location(_g._at(a, b, (lo+hi)/2), other, tolerance) == 1
                   for lo, hi in zip(cuts, cuts[1:])):
                return True
    return False


def _label(polygon, normal, rectangle, bounds, tolerance, margin):
    box = _box(bounds, margin)
    obstacles = [rectangle] if rectangle else []
    boundaries = polygon+(rectangle or [])
    boundary_edges = _g._edges(polygon)+(_g._edges(rectangle) if rectangle else [])
    limits = (min(p[0] for p in polygon)-box[0][0],
              min(p[1] for p in polygon)-box[0][1],
              max(p[0] for p in polygon)-box[2][0],
              max(p[1] for p in polygon)-box[2][1])
    _require(limits[0] <= limits[2]+tolerance and limits[1] <= limits[3]+tolerance,
             '指定サイズの数字と余白が三角バルサに収まりません。数字は縮小しません。')
    contacts = [(_g._sub(a, p), _g._sub(b, p)) for a, b in boundary_edges for p in box]
    contacts.extend((_g._sub(p, a), _g._sub(p, b))
                    for p in boundaries for a, b in _g._edges(box))
    candidates = set()
    def remember(p):
        if (limits[0]-tolerance <= p[0] <= limits[2]+tolerance
                and limits[1]-tolerance <= p[1] <= limits[3]+tolerance):
            candidates.add((p[0], p[1], 0.))
    for i, (a, b) in enumerate(contacts):
        remember(a)
        remember(b)
        for c, d in contacts[i+1:]:
            if (max(min(a[0], b[0]), min(c[0], d[0])) > min(max(a[0], b[0]), max(c[0], d[0]))+tolerance
                    or max(min(a[1], b[1]), min(c[1], d[1])) > min(max(a[1], b[1]), max(c[1], d[1]))+tolerance):
                continue
            for t in _g._contacts(a, b, c, d, tolerance):
                remember(_g._at(a, b, t))
    candidates = sorted(candidates, key=lambda p: (-_g._dot(p, normal), -p[1], p[0]))
    best, projection = None, None
    for move in candidates:
        current = _g._dot(move, normal)
        if best is not None and current < projection-tolerance:
            break
        shifted = [_add(p, move) for p in box]
        if (_g._rectangle_inside(shifted, polygon, tolerance)
                and not any(_overlap(shifted, obstacle, tolerance) for obstacle in obstacles)):
            if best is None:
                best, projection = move, current
            elif (-move[1], move[0]) < (-best[1], best[0]):
                best = move
    _require(best is not None,
             '数字を輪郭・長方形の穴に重ねず左上へ配置できません。数字は縮小しません。')
    return best


def _hull(points):
    points = sorted(set(points))
    lower, upper = [], []
    for chain, values in ((lower, points), (upper, points[::-1])):
        for point in values:
            while len(chain) >= 2 and _g._cross(_g._sub(chain[-1], chain[-2]),
                                               _g._sub(point, chain[-2])) <= 0:
                chain.pop()
            chain.append(point)
    return lower[:-1]+upper[:-1]


def _stroke_records(strokes, bounds, tolerance):
    _require(isinstance(strokes, (list, tuple)) and strokes,
             '文字の実線分を確認できません。')
    result = []
    for segment in strokes:
        _require(isinstance(segment, (list, tuple)) and len(segment) == 2,
                 '文字の実線分が不正です。')
        a, b = (_g._point(p, tolerance) for p in segment)
        _require(math.dist(a, b) > tolerance, '文字に長さを確認できない線分があります。')
        _require(all(bounds[0]-tolerance <= p[0] <= bounds[2]+tolerance
                     and bounds[1]-tolerance <= p[1] <= bounds[3]+tolerance for p in (a, b)),
                 '文字の実線分と実測境界が一致しません。')
        result.append((a, b))
    return result


def _segment_gap(a, b, c, d, tolerance):
    if _g._contacts(a, b, c, d, tolerance):
        return 0.
    return min(_g._segment_distance(a, c, d), _g._segment_distance(b, c, d),
               _g._segment_distance(c, a, b), _g._segment_distance(d, a, b))


def _strokes_fit(strokes, polygon, rectangle, margin, tolerance):
    boundaries = _g._edges(polygon)+(_g._edges(rectangle) if rectangle else [])
    for a, b in strokes:
        if (any(_g._location(p, polygon, tolerance) < 0 for p in (a, b))
                or rectangle and any(_g._location(p, rectangle, tolerance) == 1 for p in (a, b))
                or any(_segment_gap(a, b, c, d, tolerance) < margin-tolerance
                       for c, d in boundaries)):
            return False
        # Positive clearance excludes crossings. Also audit the zero-margin
        # case, where crossing a concave boundary must not pass on endpoints.
        cuts = sorted(set([0., 1.]+[t for c, d in boundaries
                                    for t in _g._contacts(a, b, c, d, tolerance)]))
        for low, high in zip(cuts, cuts[1:]):
            point = _g._at(a, b, (low+high)/2)
            if (_g._location(point, polygon, tolerance) < 0
                    or rectangle and _g._location(point, rectangle, tolerance) == 1):
                return False
    return True


def _translation_hull(polygon, points, margin):
    """Necessary convex enclosure of all feasible fixed-orientation moves."""
    hull = _hull(polygon)
    xmin = min(p[0] for p in polygon)-min(p[0] for p in points)
    xmax = max(p[0] for p in polygon)-max(p[0] for p in points)
    ymin = min(p[1] for p in polygon)-min(p[1] for p in points)
    ymax = max(p[1] for p in polygon)-max(p[1] for p in points)
    moves = [(xmin, ymin, 0.), (xmax, ymin, 0.), (xmax, ymax, 0.), (xmin, ymax, 0.)]
    for a, b in _g._edges(hull):
        vector = _g._sub(b, a)
        point = min(points, key=lambda p: _g._cross(vector, p))
        def signed(move):
            return _g._cross(vector, _g._sub(_add(move, point), a))-margin*math.dist(a, b)
        clipped = []
        for first, second in _g._edges(moves):
            left, right = signed(first), signed(second)
            if left >= 0:
                clipped.append(first)
            if (left < 0) != (right < 0):
                clipped.append(_g._at(first, second, left/(left-right)))
        moves = clipped
        if not moves:
            break
    return moves


def _stroke_label(polygon, normal, rectangle, strokes, tolerance, margin, all_moves=False):
    """Exact line-stroke clearance events; never use a sampling grid.

    A translated stroke contacts an output edge at distance margin on the
    rounded Minkowski difference of the two finite segments. Its boundary is
    made of finite offset lines and endpoint circles. Arrangement vertices and
    linear-objective circle extrema include every bounded feasible optimum.
    A convex enclosure only prunes events; every candidate is audited against
    all original finite edges, including recesses and the rectangular void.
    """
    points = [p for segment in strokes for p in segment]
    moves = _translation_hull(polygon, points, margin)
    _require(moves, f'指定高さの文字実線と{margin*10:g} mmの余白が三角バルサに収まりません。文字は縮小しません。')
    low = [min(p[k] for p in moves) for k in (0, 1)]
    high = [max(p[k] for p in moves) for k in (0, 1)]
    features = set()
    def feature(value):
        kind, a, b = value
        bounds = ([min(a[k], b[k]) for k in (0, 1)], [max(a[k], b[k]) for k in (0, 1)]) if kind == 'line' else (
            [a[k]-b for k in (0, 1)], [a[k]+b for k in (0, 1)])
        if all(bounds[0][k] <= high[k]+tolerance and bounds[1][k] >= low[k]-tolerance for k in (0, 1)):
            features.add(value)
    for a, b in _g._edges(moves):
        if math.dist(a, b) > tolerance:
            feature(('line', a, b))
    boundaries = _g._edges(polygon)+(_g._edges(rectangle) if rectangle else [])
    for a, b in boundaries:
        for c, d in strokes:
            contact = _hull([_g._sub(p, q) for p in (a, b) for q in (c, d)])
            for p, q in _g._edges(contact):
                length = math.dist(p, q)
                shift = (margin*(q[1]-p[1])/length, -margin*(q[0]-p[0])/length, 0.)
                feature(('line', _add(p, shift), _add(q, shift)))
            for point in contact:
                feature(('circle', point, margin))
    candidates = set(moves)
    def remember(point):
        if all(low[k]-tolerance <= point[k] <= high[k]+tolerance for k in (0, 1)):
            candidates.add(point)
    features = sorted(features)
    for i, first in enumerate(features):
        kind, a, b = first
        if kind == 'line':
            remember(a); remember(b)
        else:
            remember(_add(a, _mul(normal, b)))
            remember(_add(a, _mul(normal, -b)))
        for second in features[i+1:]:
            for point in _intersections(first, second, tolerance):
                remember(point)
    best, projection, accepted = None, None, []
    for move in sorted(candidates, key=lambda p: (-_g._dot(p, normal), -p[1], p[0])):
        current = _g._dot(move, normal)
        if not all_moves and best is not None and current < projection-tolerance:
            break
        translated = [(_add(a, move), _add(b, move)) for a, b in strokes]
        if _strokes_fit(translated, polygon, rectangle, margin, tolerance):
            if not any(all(abs(move[k]-other[k]) <= 32*max(math.ulp(move[k]), math.ulp(other[k]))
                           for k in (0, 1)) for other in accepted):
                accepted.append(move)
            if best is None:
                best, projection = move, current
            elif (-move[1], move[0]) < (-best[1], best[0]):
                best = move
    _require(best is not None, f'文字の実線を輪郭・長方形の穴から{margin*10:g} mm離して左上へ配置できません。文字は縮小しません。')
    return accepted if all_moves else best


def _features(polygons, clearance, segments=()):
    """Superset of exact finite-edge clearance boundaries: lines and circles."""
    result = []
    vertices = set()
    for polygon in polygons:
        vertices.update(polygon)
        for a, b in _g._edges(polygon):
            v = _g._sub(b, a)
            length = math.dist(a, b)
            normal = (-v[1]/length, v[0]/length, 0.)
            for sign in (-1., 1.):
                shift = _mul(normal, sign*clearance)
                result.append(('line', _add(a, shift), _add(b, shift)))
    for a, b in segments:
        vertices.update((a, b))
        v = _g._sub(b, a)
        length = math.dist(a, b)
        normal = (-v[1]/length, v[0]/length, 0.)
        for sign in (-1., 1.):
            shift = _mul(normal, sign*clearance)
            result.append(('line', _add(a, shift), _add(b, shift)))
    result.extend(('circle', p, clearance) for p in sorted(vertices))
    return result


def _translated(feature, shift):
    kind, a, b = feature
    return (kind, _add(a, shift), _add(b, shift) if kind == 'line' else b)


def _intersections(first, second, tolerance):
    kind, a, b = first
    other, c, d = second
    if kind == other == 'line':
        return [_g._at(a, b, t) for t in _g._contacts(a, b, c, d, tolerance)]
    if kind == 'circle' and other == 'line':
        return _intersections(second, first, tolerance)
    if kind == 'line':
        v = _g._sub(b, a)
        length = math.dist(a, b)
        unit = _mul(v, 1/length)
        delta = _g._sub(c, a)
        along = _g._dot(delta, unit)
        perpendicular = abs(_g._cross(delta, unit))
        if perpendicular > d+tolerance:
            return []
        distance = math.sqrt(max(0., (d-perpendicular)*(d+perpendicular)))
        return [_add(a, _mul(unit, t)) for t in (along-distance, along+distance)
                if -tolerance <= t <= length+tolerance]
    distance = math.dist(a, c)
    if distance <= tolerance or distance > b+d+tolerance or distance < abs(b-d)-tolerance:
        return []
    along = (b*b-d*d+distance*distance)/(2*distance)
    height2 = b*b-along*along
    if height2 < -tolerance*max(b, d):
        return []
    height = math.sqrt(max(0., height2))
    unit = _mul(_g._sub(c, a), 1/distance)
    middle = _add(a, _mul(unit, along))
    side = (-unit[1], unit[0], 0.)
    return [_add(middle, _mul(side, value)) for value in (-height, height)]


def _holes(polygon, apex, normal, direction, rectangle, glyph, tolerance, radius, margin,
           glyph_strokes=()):
    clearance = radius+margin
    separation = 2*radius+margin
    # The rectangle is excluded by this front half-plane even when not a void.
    first = max(_g._dot(_g._sub(p, apex), normal) for p in rectangle)+clearance
    last = max(_g._dot(_g._sub(p, apex), normal) for p in polygon)
    _require(first <= last+tolerance, '長方形より前縁側に指定直径の穴を配置する空間がありません。')
    obstacles = [rectangle] if glyph_strokes or glyph is None else [glyph, rectangle]
    all_edges = _g._edges(polygon)+sum((_g._edges(p) for p in obstacles), [])+list(glyph_strokes)
    low = min(_g._dot(_g._sub(p, apex), direction) for p in polygon)
    high = max(_g._dot(_g._sub(p, apex), direction) for p in polygon)
    def attempt(s):
        origin = _add(apex, _mul(normal, s))
        parameters = {low, high, -radius, radius}
        for a, b in all_edges:
            parameters.update(_g._track_clearance_events(origin, direction, a, b, clearance, tolerance))
        accepted = []
        for t in parameters:
            if not math.isfinite(t) or not low-tolerance <= t <= high+tolerance:
                continue
            center = _add(origin, _mul(direction, t))
            if (_g._location(center, polygon, tolerance) == 1
                    and all(_g._location(center, obstacle, tolerance) < 0 for obstacle in obstacles)
                    and all(_g._segment_distance(center, a, b) >= clearance-tolerance
                            for a, b in all_edges)):
                accepted.append((t, center))
        upper = [item for item in accepted if item[0] >= radius-tolerance]
        lower = [item for item in accepted if item[0] <= -radius+tolerance]
        if not upper or not lower:
            return None
        top, bottom = max(upper), min(lower)
        if top[0]-bottom[0] < separation-tolerance:
            return None
        return [dict(side=side, center=list(item[1]), radius_cm=float(radius))
                for side, item in (('upper', top), ('lower', bottom))]
    result = attempt(first)
    if result is not None:
        return result
    features = _features([polygon]+obstacles, clearance, glyph_strokes)
    # Circle centers must remain on opposite sides of the TE-normal baseline.
    for t in (-radius, radius):
        features.append(('line', _add(_add(apex, _mul(normal, first)), _mul(direction, t)),
                         _add(_add(apex, _mul(normal, last)), _mul(direction, t))))
    candidates = {first, last}
    def remember(p):
        s = _g._dot(_g._sub(p, apex), normal)
        if math.isfinite(s) and first-tolerance <= s <= last+tolerance:
            candidates.add(max(first, min(last, s)))
    for feature in features:
        kind, a, b = feature
        if kind == 'line':
            remember(a)
            remember(b)
        else:
            remember(_add(a, _mul(normal, b)))
            remember(_add(a, _mul(normal, -b)))
    for i, feature in enumerate(features):
        for other in features[i+1:]:
            for point in _intersections(feature, other, tolerance):
                remember(point)
    # An otherwise feasible upper/lower pair can first appear at the specified
    # mutual clearance. Translating the lower-center boundary by separation
    # enumerates exactly these additional cross-section events.
    shifted = [_translated(feature, _mul(direction, separation)) for feature in features]
    for feature in features:
        for other in shifted:
            for point in _intersections(feature, other, tolerance):
                remember(point)
    for s in sorted(candidates):
        result = attempt(s)
        if result is not None:
            return result
    raise TriangleDetailsError('輪郭・数字・長方形と互いの余白を保ち、上側と下側へ穴を配置できません。')


def _shift_upper_hole(holes, polygon, rectangle, glyph, normal, shift, margin, tolerance,
                      glyph_strokes=()):
    """Translate only the upper circle; reject rather than reduce the move."""
    upper = [h for h in holes if h['side'] == 'upper']
    lower = [h for h in holes if h['side'] == 'lower']
    _require(len(upper) == len(lower) == 1, '上下の穴を一意に確認できません。')
    center = _add(upper[0]['center'], _mul(normal, shift))
    radius = upper[0]['radius_cm']
    obstacles = [rectangle] if glyph_strokes or glyph is None else [rectangle, glyph]
    edges = _g._edges(polygon)+sum((_g._edges(p) for p in obstacles), [])+list(glyph_strokes)
    _require(_g._location(center, polygon, tolerance) == 1
             and all(_g._location(center, p, tolerance) < 0 for p in obstacles)
             and all(_g._segment_distance(center, a, b) >= radius+margin-tolerance
                     for a, b in edges)
             and math.dist(center, lower[0]['center']) >= radius+lower[0]['radius_cm']+margin-tolerance,
             f'上側穴を前縁方向へ{shift*10:g} mm移すと、輪郭・数字・長方形・下側穴との余白が不足します。移動量は変更しません。')
    return [dict(h, center=list(center)) if h['side'] == 'upper'
            else dict(h, center=list(h['center'])) for h in holes]


def fit_details(polygon, layout, glyph_bounds, tolerance, *, rectangle_is_hole=True,
                radius_cm, margin_cm, label_margin_cm,
                upper_hole_leading_shift_cm,
                glyph_strokes=None, stroke_shift_reference_cm=None):
    """Return glyph translation/bounds and two alignment holes, without mutation.

    Layout is the confirmed output of triangle_geometry.plan_triangle. Leading
    direction is layout.normal. Label translation maximizes its leading
    projection, then sketch Y. First place holes on the nearest feasible transverse
    track ahead of the rectangle, then shift only the upper hole along the leading
    normal. Each circle stays on its own side of the TE-normal baseline. All
    finite boundary edges and voids are audited again after the shift.
    """
    try:
        _g._tolerance(tolerance)
        polygon = _g._polygon(polygon, tolerance)
        _require(type(rectangle_is_hole) is bool, '長方形の穴指定が不正です。')
        _require(_g._number(upper_hole_leading_shift_cm) and upper_hole_leading_shift_cm >= 0,
                 '上側穴の前縁方向への移動量が不正です。')
        reference_shift = (upper_hole_leading_shift_cm if stroke_shift_reference_cm is None
                           else stroke_shift_reference_cm)
        _require(_g._number(reference_shift) and reference_shift >= 0,
                 '上側穴の移動基準が不正です。')
        _require(_g._number(radius_cm) and radius_cm > tolerance, '穴の半径が不正です。')
        _require(_g._number(margin_cm) and margin_cm >= 0
                 and _g._number(label_margin_cm) and label_margin_cm >= 0,
                 '穴または数字の余白が不正です。')
        _require(math.isfinite(radius_cm+margin_cm) and math.isfinite(2*radius_cm+margin_cm),
                 '穴の半径と余白の合計が不正です。')
        _require(isinstance(glyph_bounds, (list, tuple)) and len(glyph_bounds) == 4
                 and all(_g._number(v) for v in glyph_bounds), '数字の実測矩形が不正です。')
        x0, y0, x1, y1 = glyph_bounds
        _require(x1-x0 > tolerance and y1-y0 > tolerance, '数字の実測矩形に幅・高さがありません。')
        _require(isinstance(layout, dict) and all(k in layout for k in ('apex', 'normal', 'rectangle', 'baseline')),
                 '認識済み三角バルサの下書き情報がありません。')
        apex = _g._point(layout['apex'], tolerance)
        normal = _g._point(layout['normal'], tolerance)
        _require(abs(math.dist(normal, (0., 0., 0.))-1.) <= tolerance, '前縁方向が単位ベクトルではありません。')
        direction = _upper_direction(normal)
        rectangle = _g._polygon(layout['rectangle'], tolerance)
        _require(len(rectangle) == 4, '指定された長方形の頂点が4点ではありません。')
        _require(_g._rectangle_inside(rectangle, polygon, tolerance), '長方形が三角バルサの外周に収まりません。')
        baseline = layout['baseline']
        _require(isinstance(baseline, dict) and all(k in baseline for k in ('start', 'end')),
                 '後縁からの基準線がありません。')
        start, end = (_g._point(baseline[k], tolerance) for k in ('start', 'end'))
        _require(math.dist(start, apex) <= tolerance and _g._dot(_g._sub(end, start), normal) > tolerance
                 and abs(_g._cross(_g._sub(end, start), normal)) <= tolerance,
                 '後縁と基準線の前縁方向が一致しません。')
        # An explicitly empty label has no edges or bounding box to avoid.
        # Use the same virtual-reference and clearance checks as for strokes.
        unmarked = glyph_strokes is not None and not glyph_strokes

        def placement(displacement, strokes=()):
            moved_bounds = [x0+displacement[0], y0+displacement[1],
                            x1+displacement[0], y1+displacement[1]]
            glyph = None if unmarked else _box(moved_bounds)
            translated = [(_add(a, displacement), _add(b, displacement)) for a, b in strokes]
            holes = _holes(polygon, apex, normal, direction, rectangle, glyph,
                           tolerance, radius_cm, margin_cm, glyph_strokes=translated)
            base_upper_center = list(next(h['center'] for h in holes if h['side'] == 'upper'))
            if strokes or unmarked:
                # Only final holes exist in the DXF. The earlier common
                # pre-shift track was an implementation constraint; keep the
                # requested shift vector with an individual virtual reference.
                base_upper_center = list(_g._sub(base_upper_center, _mul(normal, reference_shift)))
                holes = [dict(h, center=base_upper_center) if h['side'] == 'upper' else h for h in holes]
            holes = _shift_upper_hole(holes, polygon, rectangle, glyph, normal,
                                     upper_hole_leading_shift_cm, margin_cm, tolerance,
                                     glyph_strokes=translated)
            if (strokes or unmarked) and upper_hole_leading_shift_cm < reference_shift:
                center = next(h['center'] for h in holes if h['side'] == 'upper')
                _require(all(_g._dot(_g._sub(center, point), normal) >= radius_cm+margin_cm-tolerance
                             for point in rectangle), '上側穴を長方形より前縁側に確保できません。')
            result = dict(displacement=list(displacement), glyph_bounds=moved_bounds, holes=holes)
            if strokes:
                result.update(glyph_placement='line_strokes', label_margin_cm=label_margin_cm,
                              glyph_strokes_cm=[[list(a), list(b)] for a, b in translated],
                              base_upper_center=base_upper_center,
                              final_upper_center=list(next(h['center'] for h in holes if h['side'] == 'upper')))
            return result
        if unmarked:
            return placement((0., 0., 0.))
        try:
            displacement = _label(polygon, normal, rectangle if rectangle_is_hole else None,
                                  glyph_bounds, tolerance, label_margin_cm)
            return placement(displacement)
        except TriangleDetailsError:
            if glyph_strokes is None:
                raise
            strokes = _stroke_records(glyph_strokes, glyph_bounds, tolerance)
            moves = _stroke_label(polygon, normal, rectangle if rectangle_is_hole else None,
                                  strokes, tolerance, label_margin_cm, all_moves=True)
            for move in moves:
                try:
                    return placement(move, strokes)
                except TriangleDetailsError as error:
                    last_error = error
            raise TriangleDetailsError('文字の実線配置候補のどれでも穴を配置できません。'+str(last_error)) from last_error
    except _g.BalsaGeometryError as error:
        raise TriangleDetailsError(str(error)) from error


def fit_details_adaptive(polygon, layout, glyph_bounds, tolerance, *, rectangle_is_hole=True,
                         upper_hole_leading_shift_cm,
                         glyph_strokes=None, radius_cm, preferred_margin_cm,
                         minimum_margin_cm, label_margin_cm,
                         stroke_shift_reference_cm=None):
    """Retry the complete layout at the specified minimum clearance.

    Legacy successful placements and their saved dictionary schema stay exactly
    unchanged. Only a fallback adds the effective clearance to its owned record.
    The number, diameter, leading shift and label margin never change.
    """
    settings=dict(label_margin_cm=label_margin_cm,
                  rectangle_is_hole=rectangle_is_hole,radius_cm=radius_cm,
                  upper_hole_leading_shift_cm=upper_hole_leading_shift_cm,
                  stroke_shift_reference_cm=stroke_shift_reference_cm)
    try:
        return fit_details(polygon,layout,glyph_bounds,tolerance,margin_cm=preferred_margin_cm,**settings)
    except TriangleDetailsError as error:
        preferred_error=error
    try:
        result=fit_details(polygon,layout,glyph_bounds,tolerance,
                           margin_cm=minimum_margin_cm,**settings)
    except TriangleDetailsError as error:
        if glyph_strokes is None:
            raise TriangleDetailsError(f'余白{preferred_margin_cm * 10:g} mm・{minimum_margin_cm * 10:g} mmのどちらでも配置できません。'+str(error)) from preferred_error
        # The DXF-only caller may provide every measured Line3D stroke. Preserve
        # both historical bbox attempts before this more precise fallback.
        for margin in (preferred_margin_cm, minimum_margin_cm):
            try:
                result = fit_details(polygon, layout, glyph_bounds, tolerance,
                                     margin_cm=margin, glyph_strokes=glyph_strokes, **settings)
            except TriangleDetailsError as stroke_error:
                last_error = stroke_error
            else:
                if margin == minimum_margin_cm:
                    result.update(hole_margin_cm=margin, preferred_hole_margin_cm=preferred_margin_cm)
                return result
        raise TriangleDetailsError(f'余白{preferred_margin_cm * 10:g} mm・{minimum_margin_cm * 10:g} mmのどちらでも配置できません。'+str(last_error)) from preferred_error
    return dict(result,hole_margin_cm=minimum_margin_cm,preferred_hole_margin_cm=preferred_margin_cm)
