"""Pure trailing-region geometry using exact recognized inner intervals.

The caller supplies the straight-line output distances. No Fusion operations, area-based choice, source-number assumptions,
outline simplification, circles for holes, text, or extrusion are performed.
"""
import importlib.util
import math
from pathlib import Path


_spec = importlib.util.spec_from_file_location(
    '_triangle_region_geometry', Path(__file__).with_name('balsa_geometry.py'))
_geo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_geo)
_details_spec = importlib.util.spec_from_file_location(
    '_triangle_region_details', Path(__file__).with_name('triangle_details.py'))
_details = importlib.util.module_from_spec(_details_spec)
_details_spec.loader.exec_module(_details)



class RegionGeometryError(ValueError):
    pass


def _require(condition, message):
    if not condition:
        raise RegionGeometryError(message)


def _point(value, tolerance):
    try:
        return _geo._point(value, tolerance)
    except _geo.BalsaGeometryError as error:
        raise RegionGeometryError(str(error)) from error


def _polygon(vertices, tolerance):
    try:
        return _geo._polygon(vertices, tolerance)
    except _geo.BalsaGeometryError as error:
        raise RegionGeometryError(str(error)) from error


def _slice(segment, start, end):
    """Retain the contributing source's exact parameter interval."""
    a, b = segment['start'], segment['end']
    ta, tb = segment['t_start'], segment['t_end']
    return dict(segment, start=_geo._at(a, b, start), end=_geo._at(a, b, end),
                t_start=ta+start*(tb-ta), t_end=ta+end*(tb-ta))


def _reverse(segment):
    return dict(segment, start=segment['end'], end=segment['start'],
                t_start=segment['t_end'], t_end=segment['t_start'])


def _boundary(outline, tolerance):
    _require(isinstance(outline, dict) and isinstance(outline.get('segments'), (list, tuple))
             and outline['segments'], '認識済み内側輪郭の区間がありません。')
    segments = []
    for source in outline['segments']:
        _require(isinstance(source, dict) and all(k in source for k in
                 ('line', 'start', 'end', 't_start', 't_end')), '内側輪郭の元区間記録が不正です。')
        _require(type(source['line']) is int and all(_geo._number(source[k]) for k in ('t_start', 't_end')),
                 '内側輪郭の元線・区間パラメータが不正です。')
        segments.append(dict(source, start=_point(source['start'], tolerance),
                             end=_point(source['end'], tolerance)))
    _require(all(a['end'] == b['start'] for a, b in zip(segments, segments[1:]+segments[:1])),
             '内側輪郭の区間が連続していません。端点は補正しません。')
    _polygon([s['start'] for s in segments], tolerance)
    return segments


def _insert_reference(segments, point, tolerance):
    """Split only for walking the paths; the front reference may lie on an edge."""
    vertices = [i for i, s in enumerate(segments) if math.dist(point, s['start']) <= tolerance]
    if vertices:
        _require(len(vertices) == 1, '前縁側基準に一致する輪郭頂点が曖昧です。')
        return segments, vertices[0]
    matches = [i for i, s in enumerate(segments)
               if _geo._on_segment(point, s['start'], s['end'], tolerance)]
    _require(len(matches) == 1, '前縁側基準が内側輪郭上の一意な位置ではありません。')
    index = matches[0]
    segment = segments[index]
    vector = _geo._sub(segment['end'], segment['start'])
    t = _geo._dot(_geo._sub(point, segment['start']), vector)/_geo._dot(vector, vector)
    _require(0 < t < 1, '前縁側基準の区間内位置が不正です。')
    first, second = _slice(segment, 0., t), _slice(segment, t, 1.)
    _require(math.dist(first['start'], first['end']) > tolerance
             and math.dist(second['start'], second['end']) > tolerance,
             '前縁側基準の接続が許容差内で曖昧です。')
    return segments[:index]+[first, second]+segments[index+1:], index+1


def _surface_paths(outline, layout, chord, tolerance):
    segments = _boundary(outline, tolerance)
    _require(isinstance(layout, dict) and all(k in layout for k in ('apex', 'normal', 'baseline', 'rectangle')),
             '認識済み後端・基準配置がありません。')
    apex, front_normal = (_point(layout[k], tolerance) for k in ('apex', 'normal'))
    _require(abs(math.sqrt(_geo._dot(front_normal, front_normal))-1.) <= tolerance,
             '基準配置の前縁方向が単位法線ではありません。')
    _require(isinstance(chord, dict) and 'start' in chord and 'end' in chord, '認識済み翼弦がありません。')
    a, b = (_point(chord[k], tolerance) for k in ('start', 'end'))
    length = math.dist(a, b)
    _require(length > tolerance, '翼弦の長さが許容差以下です。')
    direction = tuple(v/length for v in _geo._sub(b, a))
    orientation = _geo._dot(direction, front_normal)
    _require(abs(orientation)*length > tolerance, '翼弦の前後方向を基準配置から確認できません。')
    if orientation > 0:
        direction = tuple(-v for v in direction)
    left_normal = (-direction[1], direction[0], 0.)
    anchors = outline.get('connection_anchors')
    _require(isinstance(anchors, (list, tuple)) and anchors,
             '内側輪郭の認識済み前縁スロット基準がありません。')
    # inner_outline's contract appends the recognized leading-slot anchor last.
    front = _point(anchors[-1], tolerance)
    _require(_geo._dot(_geo._sub(apex, front), direction) > tolerance,
             '前縁側基準と内側後端の前後が一致しません。')
    segments, front_index = _insert_reference(segments, front, tolerance)
    matches = [i for i, s in enumerate(segments) if math.dist(s['start'], apex) <= tolerance]
    _require(len(matches) == 1, '認識済み内側後端が一意な輪郭頂点ではありません。')
    rear_index = matches[0]
    apex = segments[rear_index]['start']
    _require(all(_geo._dot(_geo._sub(s['start'], apex), direction) < -tolerance
                 for i, s in enumerate(segments) if i != rear_index),
             '内側後端が翼弦方向の一意な最後端ではありません。')
    baseline = layout['baseline']
    _require(isinstance(baseline, dict) and 'start' in baseline
             and math.dist(_point(baseline['start'], tolerance), apex) <= tolerance,
             '基準配置の始点と認識済み内側後端が一致しません。')
    paths = []
    for step in (1, -1):
        current, path = rear_index, []
        while current != front_index:
            following = (current+step) % len(segments)
            path.append(dict(segments[current]) if step == 1 else _reverse(segments[following]))
            current = following
        paths.append(path)
    _require(all(paths), '前縁側基準までの境界2経路を確認できません。')
    departures = [_geo._sub(path[0]['end'], apex) for path in paths]
    projections = [-_geo._dot(v, direction) for v in departures]
    _require(min(projections) > tolerance, '後端近傍の上下経路を翼弦方向で区別できません。')
    # Evaluate the same chord station on both first edges. The halfway station
    # lies strictly before either edge's first turn; it is not a size classifier.
    station = min(projections)/2
    heights = [_geo._dot(v, left_normal)*station/projection
               for v, projection in zip(departures, projections)]
    _require(abs(heights[0]-heights[1]) > tolerance, '内側上面・下面の接続方向が曖昧です。')
    upper, lower = paths if heights[0] > heights[1] else paths[::-1]
    return apex, front, direction, left_normal, upper, lower, segments


def _circle_hits(center, radius, path, tolerance):
    """Analytic segment/circle intersections; merge only a shared path vertex."""
    events = []
    for index, segment in enumerate(path):
        a, b = segment['start'], segment['end']
        length = math.dist(a, b)
        direction = tuple(v/length for v in _geo._sub(b, a))
        delta = _geo._sub(center, a)
        along, perpendicular = _geo._dot(delta, direction), abs(_geo._cross(direction, delta))
        discriminant = radius**2-perpendicular**2
        if discriminant < 0:
            continue
        root = math.sqrt(discriminant)
        for distance in sorted(set((along-root, along+root))):
            fraction = distance/length
            if not -tolerance/length <= fraction <= 1+tolerance/length:
                continue
            fraction = max(0., min(1., fraction))
            point = _geo._at(a, b, fraction)
            vertex = None
            for endpoint, value, key in ((a, 0., index), (b, 1., index+1)):
                if math.dist(point, endpoint) <= tolerance:
                    point, fraction, vertex = endpoint, value, key
                    break
            _require(abs(math.dist(center, point)-radius) <= tolerance,
                     '円と輪郭の交点計算が指定距離に一致しません。')
            events.append(dict(point=point, path_index=index, fraction=fraction, vertex=vertex,
                               line=segment['line'],
                               source_parameter=segment['t_start']+fraction*(segment['t_end']-segment['t_start'])))
    groups = []
    for event in events:
        matches = [group for group in groups
                   if any(math.dist(event['point'], other['point']) <= tolerance for other in group)]
        _require(len(matches) <= 1, '円と輪郭の近接交点が曖昧です。')
        if matches:
            group = matches[0]
            _require(event['vertex'] is not None
                     and all(other['vertex'] == event['vertex']
                             and math.dist(event['point'], other['point']) <= tolerance for other in group),
                     '別区間の円交点を同じ頂点として扱えません。')
            group.append(event)
        else:
            groups.append([event])
    return [group[0] for group in groups]


def _one(hits, name, path):
    _require(len(hits) == 1, f'{name}の交点が{len(hits)}候補です。側の指定または距離を確認してください。')
    hit = hits[0]
    _require(hit['vertex'] not in (0, len(path)), f'{name}の交点が前縁側基準または後端と重なっています。')
    return hit


def _prefix(path, hit):
    result = [dict(s) for s in path[:hit['path_index']]]
    if hit['fraction'] > 0:
        result.append(_slice(path[hit['path_index']], 0., hit['fraction']))
    return result


def _verify_cut(a, b, polygon, tolerance):
    _require(math.dist(a, b) > tolerance, '切断線の長さが許容差以下です。')
    for c, d in _geo._edges(polygon):
        for t in _geo._contacts(a, b, c, d, tolerance):
            point = _geo._at(a, b, t)
            _require(min(math.dist(point, a), math.dist(point, b)) <= tolerance,
                     '切断線が端点以外でも輪郭に接触・交差しています。')
    _require(_geo._location(_geo._at(a, b, .5), polygon, tolerance) == 1,
             '切断線が内側輪郭の内部を横断していません。')


def _candidate_region(upper, upper_hit, lower, lower_hit, source_polygon, apex, layout, tolerance):
    u,l=upper_hit['point'],lower_hit['point']
    _verify_cut(u, l, source_polygon, tolerance)
    retained = [_reverse(s) for s in reversed(_prefix(upper, upper_hit))]+_prefix(lower, lower_hit)
    _require(retained and retained[0]['start'] == u and retained[-1]['end'] == l
             and all(a['end'] == b['start'] for a, b in zip(retained, retained[1:])),
             '後縁側の元輪郭区間が連続していません。')
    region = _polygon([s['start'] for s in retained]+[l], tolerance)
    _require(any(math.dist(p, apex) <= tolerance for p in region), '切り出した輪郭に内側後端がありません。')
    rectangle = [_point(p, tolerance) for p in layout['rectangle']]
    _require(len(rectangle) == 4 and _geo._rectangle_inside(rectangle, region, tolerance)
             and all(_geo._location(p, region, tolerance) == 1 for p in rectangle)
             and not any(_geo._contacts(a,b,c,d,tolerance) for a,b in _geo._edges(rectangle)
                         for c,d in _geo._edges(region)),
             '既存の長方形穴が後縁側の切り出し輪郭に収まりません。')
    return region, retained


def plan_region(outline, layout, chord, tolerance, lower_side=None, *,
                upper_distance_cm, lower_distance_cm,
                hole_radius_cm, minimum_margin_cm):
    """Return the exact TE-side loop bounded by the U-L ordinary cut.

    lower_side=None requires a unique lower intersection overall. Explicit
    'leading'/'trailing' selects by the lower point's chord projection relative
    to U, then still requires uniqueness. No first/nearest/largest choice is
    made. The two distances are Euclidean, not arc lengths along the boundary.
    'containing_rectangle' first retains cuts enclosing the confirmed rectangular
    hole. If several remain, reject cuts whose polygon cannot contain the upper
    and lower circle centers ahead of that rectangle. These are exact necessary
    half-plane bounds, not a choice by size or proximity. Zero or multiple
    candidates still stop; the full glyph/circle layout remains a later check.
    T-U is construction and is allowed to pass outside the inner outline.
    """
    try:
        _geo._tolerance(tolerance)
    except _geo.BalsaGeometryError as error:
        raise RegionGeometryError(str(error)) from error
    _require(all(_geo._number(value) and value > 0 for value in
                 (upper_distance_cm,lower_distance_cm,hole_radius_cm)),
             '切断位置の距離と円穴半径は正の有限数で指定してください。')
    _require(lower_side in (None, 'leading', 'trailing', 'containing_rectangle'), '下面交点の側指定が不正です。')
    apex, front, direction, normal, upper, lower, segments = _surface_paths(outline, layout, chord, tolerance)
    upper_hits = _circle_hits(apex, upper_distance_cm, upper, tolerance)
    upper_hit = _one(upper_hits, f'{upper_distance_cm*10:g} mm先の内側上面', upper)
    u = upper_hit['point']
    lower_hits = _circle_hits(u, lower_distance_cm, lower, tolerance)
    eligible = lower_hits
    if lower_side in ('leading', 'trailing'):
        sign = -1 if lower_side == 'leading' else 1
        eligible = [hit for hit in lower_hits
                    if sign*_geo._dot(_geo._sub(hit['point'], u), direction) > tolerance]
    source_polygon = [s['start'] for s in segments]
    selection_reason = 'explicit_side_or_unique'
    hole_checks = []
    if lower_side == 'containing_rectangle':
        accepted=[]
        for hit in eligible:
            try:
                candidate, retained = _candidate_region(upper,upper_hit,lower,hit,source_polygon,apex,layout,tolerance)
            except RegionGeometryError:
                continue
            accepted.append((hit,candidate,retained))
        selection_reason = 'rectangle_containment'
        if len(accepted) > 1:
            feasible = []
            for hit, candidate, retained in accepted:
                try:
                    bounds = _details.hole_center_bounds(candidate, layout, tolerance,radius_cm=hole_radius_cm,
                        margin_cm=minimum_margin_cm)
                except _details.TriangleDetailsError as error:
                    raise RegionGeometryError(str(error)) from error
                hole_checks.append(dict(lower_point=list(hit['point']), **bounds))
                if bounds['possible']:
                    feasible.append((hit, candidate, retained))
            accepted = feasible
            selection_reason = 'rectangle_and_hole_center_bounds'
        _require(len(accepted)==1,
                 f'長方形穴と上下の円穴を配置できる{lower_distance_cm*10:g} mm先の交点が{len(accepted)}候補です。配置を一意に決められません。')
        lower_hit,region,retained=accepted[0]
        eligible=[lower_hit]
    else:
        lower_hit = _one(eligible, f'{lower_distance_cm*10:g} mm先の内側下面', lower)
        region,retained = _candidate_region(upper,upper_hit,lower,lower_hit,source_polygon,apex,layout,tolerance)
    l=lower_hit['point']
    boundaries = [dict(s, kind='inner', construction=False) for s in retained]
    boundaries.append(dict(kind='cut', start=l, end=u, construction=False))
    def public(segment):
        return dict(segment, start=list(segment['start']), end=list(segment['end']))
    result = dict(polygon=[list(p) for p in region], boundary_segments=[public(s) for s in boundaries],
                apex=list(apex), upper_point=list(u), lower_point=list(l), front_reference=list(front),
                chord_direction=list(direction), upper_normal=list(normal), lower_side=lower_side,
                upper_candidate_count=len(upper_hits), lower_candidate_count=len(lower_hits),
                selected_lower_candidate_count=len(eligible),
                selection_reason=selection_reason,
                construction_segment=dict(start=list(apex), end=list(u), construction=True),
                cut_segment=dict(start=list(u), end=list(l), construction=False),
                distance_TU_cm=upper_distance_cm, distance_UL_cm=lower_distance_cm,
                upper_source=dict(line=upper_hit['line'], parameter=upper_hit['source_parameter']),
                lower_source=dict(line=lower_hit['line'], parameter=lower_hit['source_parameter']))
    if hole_checks:
        result['hole_center_bounds'] = hole_checks
    return result
