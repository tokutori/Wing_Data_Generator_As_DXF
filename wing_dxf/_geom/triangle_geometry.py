"""Pure geometry for the recognized trailing-edge triangle-balsa layout.

All coordinates are source-sketch cm. The supplied offset and
rectangle are output dimensions only; they never
classify the wing outline.
The caller supplies its already recognized trailing guide and chord roles.
"""
import importlib.util
import math
from pathlib import Path


_spec = importlib.util.spec_from_file_location(
    '_triangle_balsa_geometry', Path(__file__).with_name('balsa_geometry.py'))
_geometry = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_geometry)



class TriangleGeometryError(ValueError):
    pass


def _require(condition, message):
    if not condition:
        raise TriangleGeometryError(message)


def _point(value, tolerance):
    try:
        return _geometry._point(value, tolerance)
    except _geometry.BalsaGeometryError as error:
        raise TriangleGeometryError(str(error)) from error


def _record(line, tolerance, name):
    _require(isinstance(line, dict) and 'start' in line and 'end' in line,
             name+'の線分座標がありません。')
    _require(line.get('is2D', True) is not False, name+'がスケッチ平面上にありません。')
    a, b = (_point(line[key], tolerance) for key in ('start', 'end'))
    length = math.dist(a, b)
    _require(length > tolerance, name+'の長さが許容差以下です。')
    return a, b, tuple(v/length for v in _geometry._sub(b, a))


def _polygon(outline, tolerance):
    _require(isinstance(outline, dict)
             and isinstance(outline.get('segments'), (list, tuple))
             and bool(outline['segments']), '認識済み内側輪郭の区間がありません。')
    segments = outline['segments']
    _require(all(isinstance(s, dict) and 'start' in s and 'end' in s for s in segments),
             '内側輪郭の区間座標が不正です。')
    starts = [_point(s['start'], tolerance) for s in segments]
    ends = [_point(s['end'], tolerance) for s in segments]
    _require(all(a == b for a, b in zip(ends, starts[1:]+starts[:1])),
             '内側輪郭の区間端点が連続していません。座標は補正しません。')
    try:
        return _geometry._polygon(starts, tolerance)
    except _geometry.BalsaGeometryError as error:
        raise TriangleGeometryError(str(error)) from error


def _segment_inside(a, b, polygon, tolerance):
    """Every open subinterval must be interior; boundary endpoints are allowed."""
    if any(_geometry._location(p, polygon, tolerance) < 0 for p in (a, b)):
        return False
    cuts = [0., 1.]
    endpoint_tolerance = tolerance/math.dist(a, b)
    for c, d in _geometry._edges(polygon):
        for t in _geometry._contacts(a, b, c, d, tolerance):
            # Arithmetic at the same boundary endpoint can yield 1-epsilon.
            # Snap endpoint parameters only; internal events remain distinct.
            cuts.append(0. if t <= endpoint_tolerance else
                        1. if t >= 1.-endpoint_tolerance else t)
    cuts = sorted(set(cuts))
    return all(_geometry._location(_geometry._at(a, b, (lo+hi)/2), polygon, tolerance) == 1
               for lo, hi in zip(cuts, cuts[1:]) if hi > lo)


def _support_ends(polygon, index, tolerance):
    """Follow either exact boundary interval chain until its first real turn."""
    result = set()
    for step in (-1, 1):
        current = (index+step) % len(polygon)
        origin = polygon[index]
        direction = _geometry._sub(polygon[current], origin)
        length = math.dist(origin, polygon[current])
        for _ in polygon:
            following = (current+step) % len(polygon)
            delta = _geometry._sub(polygon[following], origin)
            if (following == index
                    or abs(_geometry._cross(direction, delta)) > tolerance*length
                    or _geometry._dot(delta, direction)
                    <= _geometry._dot(_geometry._sub(polygon[current], origin), direction)):
                break
            current = following
        result.add(current)
    return result


def plan_triangle(outline, trailing, chord, tolerance, *, distance_cm,
                  width_cm, depth_cm):
    """Return TE->Q and a rectangle extending from Q toward the leading edge.

    Both guide ends must coincide with unique vertices of the ordered inner
    boundary. Their incident support chains must share exactly one vertex:
    the trailing apex. Collinear subdivisions retain every source interval.
    Source line IDs and source-line extensions do
    not participate. The interior anchor and chord orient the front direction
    independently of either input line's endpoint order.
    """
    try:
        _geometry._tolerance(tolerance)
    except _geometry.BalsaGeometryError as error:
        raise TriangleGeometryError(str(error)) from error
    _require(all(_geometry._number(value) and value > 0 for value in (distance_cm,width_cm,depth_cm)),
             '後縁からの距離と長方形の寸法は正の有限数で指定してください。')
    polygon = _polygon(outline, tolerance)
    a, b, guide_direction = _record(trailing, tolerance, '後縁補助線')
    _, _, chord_direction = _record(chord, tolerance, '翼弦線')
    _require('interior_anchor' in outline, '前後を判定する内側アンカーがありません。')
    anchor = _point(outline['interior_anchor'], tolerance)
    _require(_geometry._location(anchor, polygon, tolerance) == 1,
             '前後を判定するアンカーが内側輪郭の内部にありません。')
    indices = []
    for endpoint in (a, b):
        matches = [i for i, p in enumerate(polygon) if math.dist(endpoint, p) <= tolerance]
        _require(len(matches) == 1, '後縁補助線の端点に一致する内側輪郭頂点が一意ではありません。')
        indices.append(matches[0])
    _require(indices[0] != indices[1], '後縁補助線の両端が同じ内側輪郭頂点です。')
    neighbors = [_support_ends(polygon, i, tolerance) for i in indices]
    common = neighbors[0] & neighbors[1]
    _require(len(common) == 1, '後縁側の内側支持辺の共通頂点を一意に確認できません。')
    apex = polygon[next(iter(common))]
    rear_projection = _geometry._dot(_geometry._sub(apex, anchor), chord_direction)
    _require(abs(rear_projection) > tolerance, '翼弦方向から前後を判定できません。')
    if rear_projection < 0:
        chord_direction = tuple(-v for v in chord_direction)
    _require(all(_geometry._dot(_geometry._sub(p, apex), chord_direction) < -tolerance
                 for p in polygon if p != apex),
             '支持辺の共通頂点が翼弦方向の一意な後端ではありません。')
    _require(all(_geometry._dot(_geometry._sub(apex, p), chord_direction) > tolerance
                 for p in (a, b)), '後端が後縁補助線の両端より後方にありません。')
    _require(_segment_inside(a, b, polygon, tolerance),
             '後縁補助線が内側輪郭を内部で横断していません。')
    foot = tuple(x+_geometry._dot(_geometry._sub(apex, a), guide_direction)*u
                 for x, u in zip(a, guide_direction))
    normal = (-guide_direction[1], guide_direction[0], 0.)
    front_projection = _geometry._dot(_geometry._sub(anchor, foot), normal)
    _require(abs(front_projection) > tolerance, '後縁補助線に対する前縁側を判定できません。')
    if front_projection < 0:
        normal = tuple(-v for v in normal)
    _require(_geometry._dot(_geometry._sub(apex, foot), normal) < -tolerance,
             '後端と内側アンカーが後縁補助線の前後に分かれていません。')
    _require(_geometry._dot(normal, chord_direction)*math.dist(apex, anchor) < -tolerance,
             '補助線の前縁法線と翼弦方向が整合しません。')
    end = tuple(x+distance_cm*n for x, n in zip(foot, normal))
    _require(_geometry._location(end, polygon, tolerance) == 1
             and _segment_inside(apex, end, polygon, tolerance),
             '後端から指定の終点までの線が内側輪郭に収まりません。')
    # Derive the transverse direction from the oriented normal, ensuring the
    # same vertex ordering after reversing either input line's endpoints.
    across = (-normal[1], normal[0], 0.)
    first = tuple(x-width_cm*u/2 for x, u in zip(end, across))
    second = tuple(x+width_cm*u/2 for x, u in zip(end, across))
    rectangle = [first, second,
                 tuple(x+depth_cm*n for x, n in zip(second, normal)),
                 tuple(x+depth_cm*n for x, n in zip(first, normal))]
    _require(_geometry._rectangle_inside(rectangle, polygon, tolerance),
             f'指定の{width_cm*10:g} mm × {depth_cm*10:g} mm長方形が内側輪郭に収まりません。')
    center = tuple(x+depth_cm*n/2 for x, n in zip(end, normal))
    _require(_geometry._location(center, polygon, tolerance) == 1,
             '長方形の内部が内側輪郭に収まりません。')
    return dict(apex=list(apex), foot=list(foot), normal=list(normal),
                baseline=dict(start=list(apex), end=list(end)),
                rectangle=[list(p) for p in rectangle],
                distance_cm=distance_cm, width_cm=width_cm, depth_cm=depth_cm)
