"""Pure geometry for the strip between the two recognized stringer offsets.

Coordinates and clearances are in cm. No Fusion imports, area-based selection,
outline simplification, glyph scaling, or automatic text rotation are used.
Returned polygons omit the repeated closing vertex. Geometric equality uses
the caller's point tolerance; input data is never changed.
"""
import math
import re
import unicodedata


class BalsaGeometryError(ValueError):
    pass


def _require(condition, message):
    if not condition:
        raise BalsaGeometryError(message)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _tolerance(value):
    _require(_number(value) and value > 0, '幾何計算の許容差が不正です。')


def _point(value, tolerance):
    _require(isinstance(value, (list, tuple)) and len(value) == 3
             and all(_number(v) for v in value), '輪郭座標が不正です。')
    _require(abs(value[2]) <= tolerance, '輪郭がスケッチXY平面上にありません。')
    return tuple(float(v) for v in value)


def _sub(a, b):
    return tuple(x-y for x, y in zip(a, b))


def _dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def _cross(a, b):
    return a[0]*b[1]-a[1]*b[0]


def _at(a, b, t):
    if t == 0:
        return a
    if t == 1:
        return b
    return tuple(x+t*(y-x) for x, y in zip(a, b))


def _edges(points):
    return list(zip(points, points[1:]+points[:1]))


def _on_segment(p, a, b, tolerance):
    v = _sub(b, a)
    length = math.dist(a, b)
    return (abs(_cross(v, _sub(p, a))) <= tolerance*length
            and -tolerance*length <= _dot(_sub(p, a), v) <= length**2+tolerance*length)


def _contacts(a, b, c, d, tolerance):
    """Parameters on a-b for point contacts or ends of a collinear overlap."""
    v, w, delta = _sub(b, a), _sub(d, c), _sub(c, a)
    lv, lw = math.dist(a, b), math.dist(c, d)
    den = _cross(v, w)
    if den != 0:
        t, u = _cross(delta, w)/den, _cross(delta, v)/den
        if -tolerance/lv <= t <= 1+tolerance/lv and -tolerance/lw <= u <= 1+tolerance/lw:
            return [max(0., min(1., t))]
        return []
    if abs(_cross(v, delta)) > tolerance*lv:
        return []
    low, high = sorted(_dot(_sub(p, a), v)/lv**2 for p in (c, d))
    low, high = max(0., low), min(1., high)
    return [low, high] if low <= high else []


def _location(point, polygon, tolerance):
    inside = False
    for a, b in _edges(polygon):
        if _on_segment(point, a, b, tolerance):
            return 0
        if (a[1] > point[1]) != (b[1] > point[1]):
            x = a[0]+(point[1]-a[1])*(b[0]-a[0])/(b[1]-a[1])
            if point[0] < x:
                inside = not inside
    return 1 if inside else -1


def _polygon(points, tolerance):
    _require(isinstance(points, (list, tuple)) and len(points) >= 3,
             '閉じた輪郭の頂点を確認できません。')
    result = [_point(p, tolerance) for p in points]
    edges = _edges(result)
    _require(all(math.dist(a, b) > tolerance for a, b in edges),
             '輪郭にゼロ長または許容差以下の辺があります。')
    for i, (a, b) in enumerate(edges):
        for j in range(i+1, len(edges)):
            c, d = edges[j]
            contacts = [_at(a, b, t) for t in _contacts(a, b, c, d, tolerance)]
            shared = b if j == i+1 else (a if i == 0 and j == len(edges)-1 else None)
            _require(not contacts if shared is None else
                     all(math.dist(p, shared) <= tolerance for p in contacts),
                     '輪郭が自己交差・重複・曖昧な接触を含みます。')
    return result


def _frame(plans, tolerance):
    _require(isinstance(plans, (list, tuple)) and len(plans) == 2
             and all(isinstance(p, dict) for p in plans), '前縁側・後縁側の平行線が必要です。')
    by = {p.get('side'): p for p in plans}
    _require(set(by) == {'leading', 'trailing'}, '平行線の前縁側・後縁側が一意ではありません。')
    lines = [tuple(_point(by[side][k], tolerance) for k in ('start', 'end'))
             for side in ('leading', 'trailing')]
    a, b = lines[0]
    length = math.dist(a, b)
    _require(length > tolerance and math.dist(*lines[1]) > tolerance, '平行線の長さが不正です。')
    direction = tuple(v/length for v in _sub(b, a))
    normal = (-direction[1], direction[0], 0.)
    separation = [_dot(_sub(p, a), normal) for p in lines[1]]
    _require(abs(separation[0]-separation[1]) <= tolerance, '切断線が平行ではありません。')
    width = sum(separation)/2
    _require(abs(width) > tolerance, '切断線が重なり、バルサの幅を確認できません。')
    if width < 0:
        normal = tuple(-v for v in normal)
        width = -width
    return lines, normal, width


def _cut_events(polygon, line, normal, tolerance):
    """Keep exact edge fractions; only adjacent edges may share one cut vertex."""
    events = []
    for index, (a, b) in enumerate(_edges(polygon)):
        fa, fb = (_dot(_sub(p, line[0]), normal) for p in (a, b))
        _require(not (abs(fa) <= tolerance and abs(fb) <= tolerance),
                 '切断線と元輪郭の辺が重なっています。')
        if abs(fa) <= tolerance:
            events.append((a, index, 0.))
        elif abs(fb) <= tolerance:
            events.append((b, index, 1.))
        elif fa*fb < 0:
            t = fa/(fa-fb)
            events.append((_at(a, b, t), index, t))
    clusters = []
    for event in events:
        matches = [group for group in clusters
                   if any(math.dist(event[0], other[0]) <= tolerance for other in group)]
        _require(len(matches) <= 1, '切断交点の接続が曖昧です。')
        if matches:
            group = matches[0]
            _require(all(math.dist(event[0], other[0]) <= tolerance
                         and event[2] in (0., 1.) and other[2] in (0., 1.)
                         and (event[1]+int(event[2])) % len(polygon)
                         == (other[1]+int(other[2])) % len(polygon) for other in group),
                     '別の切断交点を許容差内で同一視できません。')
            group.append(event)
        else:
            clusters.append([event])
    _require(len(clusters) == 2, '切断領域が複数または接線接触を含み、一意に切り出せません。')
    points = [g[0][0] for g in clusters]
    _require(all(any(math.dist(p, q) <= tolerance for q in points) for p in line)
             and all(any(math.dist(p, q) <= tolerance for q in line) for p in points),
             '平行線の端点が現在の輪郭との交点に一致しません。')
    _require(_location(_at(*points, .5), polygon, tolerance) == 1,
             '切断線の内部区間を確認できません。')
    return events, points


def strip_polygon(outline, plans, tolerance):
    """Clip exact inner-boundary intervals and trace one closed strip boundary.

    Retained source vertices are not simplified. Intersections only shorten the
    source interval containing the cut. Separate components/touches fail closed.
    """
    _tolerance(tolerance)
    _require(isinstance(outline, dict) and isinstance(outline.get('segments'), (list, tuple))
             and outline['segments'], '内側輪郭の区間がありません。')
    segments = outline['segments']
    starts = [_point(s['start'], tolerance) for s in segments]
    ends = [_point(s['end'], tolerance) for s in segments]
    _require(all(a == b for a, b in zip(ends, starts[1:]+starts[:1])),
             '元輪郭の区間端点が連続していません。座標を変更せず切り出せません。')
    polygon = _polygon(starts, tolerance)
    lines, normal, width = _frame(plans, tolerance)
    cuts = [_cut_events(polygon, line, normal, tolerance) for line in lines]
    fractions = [[0., 1.] for _ in polygon]
    for events, _ in cuts:
        for _, index, t in events:
            fractions[index].append(t)
    pieces = []
    for index, (a, b) in enumerate(_edges(polygon)):
        values = sorted(set(fractions[index]))
        for lo, hi in zip(values, values[1:]):
            p, q = _at(a, b, lo), _at(a, b, hi)
            distance = _dot(_sub(_at(p, q, .5), lines[0][0]), normal)
            if 0 < distance < width:
                _require(math.dist(p, q) > tolerance, '切断位置に許容差以下の曖昧な辺があります。')
                pieces.append((p, q))
    pieces.extend(tuple(points) for _, points in cuts)
    vertices, members, adjacency, keys = [], [], [], set()
    def node(point):
        matches = [i for i, group in enumerate(members)
                   if any(math.dist(point, p) <= tolerance for p in group)]
        _require(len(matches) <= 1, '切り出し輪郭の接続が曖昧です。')
        if matches:
            i = matches[0]
            _require(all(math.dist(point, p) <= tolerance for p in members[i]),
                     '切り出し輪郭の端点が許容差を超えて連鎖しています。')
            members[i].append(point)
            return i
        vertices.append(point)
        members.append([point])
        adjacency.append([])
        return len(vertices)-1
    for a, b in pieces:
        i, j = node(a), node(b)
        key = tuple(sorted((i, j)))
        _require(i != j and key not in keys, '切り出し輪郭の辺が重複しています。')
        keys.add(key)
        adjacency[i].append(j)
        adjacency[j].append(i)
    _require(vertices and all(len(neighbors) == 2 for neighbors in adjacency),
             '切り出し輪郭が閉じないか、接続が分岐しています。')
    start = min(range(len(vertices)), key=lambda i: vertices[i])
    ordered, visited, previous, current = [], set(), None, start
    while current not in visited:
        visited.add(current)
        ordered.append(vertices[current])
        options = [i for i in adjacency[current] if i != previous]
        following = min(options, key=lambda i: vertices[i])
        previous, current = current, following
    _require(current == start and len(visited) == len(vertices),
             '切り出し輪郭が複数の閉領域に分かれています。')
    return [list(p) for p in _polygon(ordered, tolerance)]


def parse_rib_number(document_name):
    """Return the unique digit string after 番翼-; retain leading zeroes."""
    _require(isinstance(document_name, str), 'デザイン名が文字列ではありません。')
    name = unicodedata.normalize('NFKC', document_name).strip()
    matches = list(re.finditer(r'番翼\s*-\s*([0-9]+)', name))
    _require(name.count('番翼') == 1 and len(matches) == 1 and matches[0].start() > 0,
             'デザイン名「○○番翼-番号」から翼番号を一意に抽出できません。')
    match = matches[0]
    suffix = name[match.end():]
    _require(not re.match(r'\s*(?:[.\-+/,~〜～_]\s*[0-9]|[eE][+-]?[0-9])', suffix),
             '小数・範囲・複数番号を単一の翼番号として扱えません。')
    return match.group(1)


def _rectangle_inside(rectangle, polygon, tolerance):
    """Boundary-inclusive containment of every rectangle edge, not just corners."""
    if any(_location(p, polygon, tolerance) < 0 for p in rectangle):
        return False
    for a, b in _edges(rectangle):
        cuts = [0., 1.]
        for c, d in _edges(polygon):
            cuts.extend(_contacts(a, b, c, d, tolerance))
        cuts = sorted(set(cuts))
        if any(_location(_at(a, b, (lo+hi)/2), polygon, tolerance) < 0
               for lo, hi in zip(cuts, cuts[1:])):
            return False
    return True


def fit_label(polygon, plans, glyph_bounds, tolerance, *, margin_cm):
    """Translate a measured, already rotated glyph box without resizing it.

    Expand the box on each of its four sides by margin_cm. Contact of this
    clearance box with the strip boundary is allowed. Search vertices of the
    translation-space contact arrangement: polygon edge minus box corner, and
    polygon vertex minus box edge. Every bounded feasible placement component
    has such vertices, including exact-fit point/line components. This avoids
    a sampling grid that could miss a narrow valid placement.

    Minimize displacement along leading->trailing first, then sketch Y, then X.
    Clearance and placement concern the entire supplied box, not its font size.
    """
    _tolerance(tolerance)
    _require(_number(margin_cm) and margin_cm >= 0, '文字の余白が不正です。')
    polygon = _polygon(polygon, tolerance)
    _, normal, _ = _frame(plans, tolerance)
    _require(isinstance(glyph_bounds, (list, tuple)) and len(glyph_bounds) == 4
             and all(_number(v) for v in glyph_bounds), '文字の実測矩形が不正です。')
    x0, y0, x1, y1 = glyph_bounds
    _require(x1-x0 > tolerance and y1-y0 > tolerance, '文字の実測矩形に幅・高さがありません。')
    x0, y0, x1, y1 = x0-margin_cm, y0-margin_cm, x1+margin_cm, y1+margin_cm
    rectangle = [(x0, y0, 0.), (x1, y0, 0.), (x1, y1, 0.), (x0, y1, 0.)]
    limits = (min(p[0] for p in polygon)-x0, min(p[1] for p in polygon)-y0,
              max(p[0] for p in polygon)-x1, max(p[1] for p in polygon)-y1)
    _require(limits[0] <= limits[2]+tolerance and limits[1] <= limits[3]+tolerance,
             '指定サイズの文字と余白がバルサ輪郭に収まりません。文字は縮小しません。')
    contacts = [(tuple(_sub(a, corner)), tuple(_sub(b, corner)))
                for a, b in _edges(polygon) for corner in rectangle]
    contacts.extend((tuple(_sub(vertex, a)), tuple(_sub(vertex, b)))
                    for vertex in polygon for a, b in _edges(rectangle))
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
            for t in _contacts(a, b, c, d, tolerance):
                remember(_at(a, b, t))
    # Treat numerically equal primary objectives as ties for the Y preference.
    candidates = sorted(candidates, key=lambda p: (_dot(p, normal), p[1], p[0]))
    best = None
    best_projection = None
    for move in candidates:
        projection = _dot(move, normal)
        if best is not None and projection > best_projection+tolerance:
            break
        moved = [tuple(v+d for v, d in zip(p, move)) for p in rectangle]
        if _rectangle_inside(moved, polygon, tolerance):
            if best is None:
                best, best_projection = move, projection
            elif (move[1], move[0]) < (best[1], best[0]):
                best = move
    _require(best is not None, '指定サイズの文字と余白を窪みに重ねず配置できません。文字は縮小しません。')
    return list(best)


def _segment_distance(point, a, b):
    vector = _sub(b, a)
    t = max(0., min(1., _dot(_sub(point, a), vector)/_dot(vector, vector)))
    return math.dist(point, _at(a, b, t))


def _track_clearance_events(origin, direction, a, b, clearance, tolerance):
    """Parameters at intersections with an edge capsule's lines and end circles.

    Full endpoint circles may contribute extra candidates. The caller audits
    each candidate against every finite segment, so these cannot enlarge the
    accepted region. Parallel offset edges need no special sampling: their
    finite ends contribute the necessary events.
    """
    vector = _sub(b, a)
    length = math.dist(a, b)
    denominator = _cross(vector, direction)
    result = []
    if denominator != 0:
        signed = _cross(vector, _sub(origin, a))
        for side in (-1., 1.):
            t = (side*clearance*length-signed)/denominator
            point = tuple(x+t*u for x, u in zip(origin, direction))
            projection = _dot(_sub(point, a), vector)/length
            if -tolerance <= projection <= length+tolerance:
                result.append(t)
    for endpoint in (a, b):
        delta = _sub(endpoint, origin)
        projection = _dot(delta, direction)
        perpendicular = abs(_cross(delta, direction))
        if perpendicular <= clearance:
            distance = math.sqrt(max(0., (clearance-perpendicular)*(clearance+perpendicular)))
            result.extend((projection-distance, projection+distance))
    return result


def fit_holes(polygon, plans, glyph_bounds, tolerance, *, radius_cm, margin_cm):
    """Place two holes above-left and below-right in source sketch coordinates.

    Each center follows a line halfway between the stringer centerline and its
    corresponding 20 mm offset (one quarter / three quarters of strip width).
    Circle edges keep margin_cm from every exact polygon edge and the already
    positioned glyph bounding box. The leading hole maximizes sketch Y; the
    trailing hole minimizes it. The actual circle remains in its own half.

    Feasible track endpoints occur at the analytic clearance boundary of a
    finite polygon or glyph-box edge. Enumerating these capsule intersections
    preserves even isolated feasible positions, without a sampling grid.
    """
    _tolerance(tolerance)
    _require(_number(radius_cm) and radius_cm > tolerance,
             '穴の半径が不正です。')
    _require(_number(margin_cm) and margin_cm >= 0,
             '穴の余白が不正です。')
    clearance = radius_cm+margin_cm
    _require(math.isfinite(clearance), '穴の半径と余白の合計が不正です。')
    polygon = _polygon(polygon, tolerance)
    try:
        lines, normal, width = _frame(plans, tolerance)
    except (KeyError, TypeError) as error:
        raise BalsaGeometryError('前縁側・後縁側の平行線の座標が不正です。') from error
    _require(isinstance(glyph_bounds, (list, tuple)) and len(glyph_bounds) == 4
             and all(_number(v) for v in glyph_bounds), '文字の実測矩形が不正です。')
    x0, y0, x1, y1 = glyph_bounds
    _require(x1-x0 > tolerance and y1-y0 > tolerance,
             '文字の実測矩形に幅・高さがありません。')
    rectangle = [(x0, y0, 0.), (x1, y0, 0.), (x1, y1, 0.), (x0, y1, 0.)]
    _require(_rectangle_inside(rectangle, polygon, tolerance),
             '配置済みの文字がバルサ輪郭からはみ出しています。')
    base = lines[0][0]
    _require(all(-tolerance <= _dot(_sub(p, base), normal) <= width+tolerance
                 for p in polygon), 'バルサ輪郭が平行線の間に収まっていません。')
    _require(width/4 >= radius_cm-tolerance,
             '左右それぞれの領域に指定直径の穴が収まりません。')
    direction = (-normal[1], normal[0], 0.)
    _require(abs(direction[1]) > 1e-6,
             'ストリンガー線が水平に近いため、穴の上側・下側を一意に配置できません。')
    if direction[1] < 0:
        direction = tuple(-v for v in direction)
    boundary = _edges(polygon)
    glyph_edges = _edges(rectangle)
    ymin, ymax = min(p[1] for p in polygon), max(p[1] for p in polygon)
    result = []
    for side, fraction in (('leading_upper', .25), ('trailing_lower', .75)):
        origin = tuple(p+fraction*width*n for p, n in zip(base, normal))
        tmin, tmax = ((y-origin[1])/direction[1] for y in (ymin, ymax))
        candidates = set()
        for a, b in boundary+glyph_edges:
            for t in _track_clearance_events(origin, direction, a, b, clearance, tolerance):
                if math.isfinite(t) and tmin-tolerance <= t <= tmax+tolerance:
                    candidates.add(tuple(p+t*u for p, u in zip(origin, direction)))
        accepted = []
        for center in candidates:
            if (_location(center, polygon, tolerance) != 1
                    or _location(center, rectangle, tolerance) >= 0):
                continue
            if all(_segment_distance(center, a, b) >= clearance-tolerance
                   for a, b in boundary+glyph_edges):
                accepted.append(center)
        _require(accepted, '輪郭・窪み・数字から指定の余白を確保して穴を配置できません。')
        choose = max if side == 'leading_upper' else min
        center = choose(accepted, key=lambda p: (p[1], p[0]))
        result.append(dict(side=side, center=list(center), radius_cm=float(radius_cm)))
    _require(result[0]['center'][1] > result[1]['center'][1]+tolerance,
             '穴を左上・右下の位置関係に配置できません。')
    return result
