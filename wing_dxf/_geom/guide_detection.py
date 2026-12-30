"""Candidate detection for the confirmed sketch coordinate convention.

Coordinates and point tolerance are in cm; angular tolerance is in radians.
Geometry identifies candidates, not their engineering meaning. The Fusion
entry point requires the user to confirm the selected candidates before writes.
"""

from collections import deque
import math


class DetectionError(ValueError):
    pass


def _distance(a, b):
    return math.dist(a, b)


def _vector(line):
    return tuple(b - a for a, b in zip(line['start'], line['end']))


def _one(candidates, role):
    if len(candidates) != 1:
        labels = ', '.join(str(line['index'] + 1) for line in candidates)
        raise DetectionError(f'{role}候補が{len(candidates)}本です。1本に特定できません。'
                             + (f' 線番号: {labels}' if labels else ''))
    return candidates[0]


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _bounds_longitudinal_projection(line, points, span, tolerance):
    """Test extrema along this candidate, independent of the sketch X extrema."""
    vector = _vector(line)
    length = _distance(line['start'], line['end'])
    if abs(vector[0]) < span / 2:
        return False
    direction = tuple(value / length for value in vector)
    projections = [sum((p - a) * u for p, a, u in zip(point, line['start'], direction))
                   for point in points]
    return min(projections) >= -tolerance and max(projections) <= length + tolerance


def _spans_outline(line, lines, excluded, tolerance):
    """Require the spar to contain all transverse outline intersections.

An intersection may be inside a source edge (the imported sketches do this).
The guide may extend past the contour; guide endpoints do not define the wing
boundary. A guide ending inside that boundary cannot supply the full span.
Collinear supporting edges are ambiguous and rejected. Construction geometry
cannot supply a boundary.
"""
    start, vector = line['start'], _vector(line)
    length = _distance(line['start'], line['end'])
    hits = []
    for edge in lines:
        if edge['index'] in excluded or edge['construction']:
            continue
        delta = tuple(p - a for p, a in zip(edge['start'], start))
        edge_vector = _vector(edge)
        denominator = _cross(vector, edge_vector)
        if abs(denominator) <= tolerance**2:
            if abs(_cross(delta, vector)) / length <= tolerance:
                raise DetectionError('桁候補と輪郭の共線重なりがあり、横断位置を確定できません。')
            continue
        along = _cross(delta, edge_vector) / denominator
        edge_parameter = _cross(delta, vector) / denominator
        edge_margin = tolerance / _distance(edge['start'], edge['end'])
        if -edge_margin <= edge_parameter <= 1 + edge_margin:
            hits.append(along * length)
    return (bool(hits) and max(hits) - min(hits) > tolerance
            and min(hits) >= -tolerance and max(hits) <= length + tolerance)


def _intersect_interior(first, second, tolerance):
    a, b = _vector(first), _vector(second)
    delta = tuple(y - x for x, y in zip(first['start'], second['start']))
    denominator = _cross(a, b)
    if abs(denominator) <= tolerance**2:
        return False
    u, v = _cross(delta, b) / denominator, _cross(delta, a) / denominator
    margin_a, margin_b = tolerance / math.dist(first['start'], first['end']), tolerance / math.dist(second['start'], second['end'])
    return margin_a < u < 1 - margin_a and margin_b < v < 1 - margin_b


def _has_two_remaining_paths(lines, excluded, leading, trailing, tolerance):
    """Require two edge-disjoint polyline paths after removing all 3 guides.

This checks that the chord is not the sole closing edge of an open outline.
It is a topology guard, not an aerodynamic classification of arbitrary shapes.
Duplicate/overlapping edges are rejected, including differently split copies;
construction segments cannot close the paths.
"""
    remaining = [line for line in lines
                 if line['index'] not in excluded and not line['construction']]
    for i, first in enumerate(remaining):
        start, vector = first['start'], _vector(first)
        length = _distance(first['start'], first['end'])
        for second in remaining[i + 1:]:
            deltas = [tuple(p - a for p, a in zip(point, start))
                      for point in (second['start'], second['end'])]
            if any(abs(_cross(delta, vector)) / length > tolerance for delta in deltas):
                continue
            low, high = sorted(sum(d * v for d, v in zip(delta, vector)) / length
                               for delta in deltas)
            if min(length, high) - max(0, low) > tolerance:
                raise DetectionError('輪郭線の重複・部分重なりがあり、2経路を確認できません。')
    vertices, graph = [], {}

    def vertex(point):
        matches = [i for i, known in enumerate(vertices) if _distance(point, known) <= tolerance]
        if len(matches) > 1:
            raise DetectionError('端点の接続が許容差内で曖昧です。')
        if matches:
            return matches[0]
        vertices.append(point)
        graph[len(vertices) - 1] = {}
        return len(vertices) - 1

    source, sink = vertex(leading), vertex(trailing)
    for line in remaining:
        a, b = vertex(line['start']), vertex(line['end'])
        if a == b:
            continue
        graph[a][b] = 1
        graph[b][a] = 1
    for _ in range(2):
        previous, queue = {source: None}, deque([source])
        while queue and sink not in previous:
            node = queue.popleft()
            for neighbor, capacity in graph[node].items():
                if capacity > 0 and neighbor not in previous:
                    previous[neighbor] = node
                    queue.append(neighbor)
        if sink not in previous:
            return False
        node = sink
        while previous[node] is not None:
            parent = previous[node]
            graph[parent][node] -= 1
            graph[node][parent] = graph[node].get(parent, 0) + 1
            node = parent
    return True


def detect_guides(lines, point_tolerance, angle_tolerance=1e-6):
    """Return 3 distinct candidate indices, or raise before any mutation.

Supported convention: leading end towards negative X, trailing towards positive
X; a long chord spans all endpoints projected along its own direction. A long
X-parallel datum shares the leading end. The spar is perpendicular to either
the chord or that datum, crosses both internally, and contains the outermost
intersections with normal polyline geometry. Its endpoints may extend beyond
the outline. Both angular conventions use the supplied angle tolerance;
neither is an approximate near-vertical test. No exact origin alignment is required.
Each role is one SketchLine. These are explicit supported geometric conventions,
not a universal inference of design intent from arbitrary drawings.
"""
    if not math.isfinite(point_tolerance) or point_tolerance <= 0:
        raise DetectionError('点の許容差が不正です。')
    if not math.isfinite(angle_tolerance) or not 0 < angle_tolerance < .01:
        raise DetectionError('角度の許容差が不正です。')
    if not lines or len({line['index'] for line in lines}) != len(lines):
        raise DetectionError('線データが空、または線番号が重複しています。')
    for line in lines:
        points = (line['start'], line['end'])
        if any(len(p) != 3 or not all(math.isfinite(v) for v in p) for p in points):
            raise DetectionError('非有限または不正な座標があります。')
        if not line['is2D'] or any(abs(p[2]) > point_tolerance for p in points):
            raise DetectionError('スケッチ平面外の直線は未対応です。')
        if _distance(*points) <= point_tolerance:
            raise DetectionError('長さが許容差以下の直線があります。')

    minimum = min(p[0] for line in lines for p in (line['start'], line['end']))
    maximum = max(p[0] for line in lines for p in (line['start'], line['end']))
    span = maximum - minimum
    if span <= 100 * point_tolerance:
        raise DetectionError('X方向の幅が不足しています。')
    points = [point for line in lines for point in (line['start'], line['end'])]
    chords = [line for line in lines
              if _bounds_longitudinal_projection(line, points, span, point_tolerance)]
    chord = _one(chords, '翼弦線')
    leading, trailing = sorted((chord['start'], chord['end']), key=lambda point: point[0])
    angular_limit = math.sin(angle_tolerance)
    horizontals = [line for line in lines if line['index'] != chord['index']
                   and min(_distance(line['start'], leading), _distance(line['end'], leading)) <= point_tolerance
                   and _distance(line['start'], line['end']) >= span / 2
                   and abs(_vector(line)[1]) / _distance(line['start'], line['end']) <= angular_limit
                   and abs(_vector(line)[1]) <= point_tolerance]
    horizontal = _one(horizontals, '水平基準線')
    axes = [(_vector(axis), _distance(axis['start'], axis['end']))
            for axis in (chord, horizontal)]

    def perpendicular_to_axis(line):
        vector, length = _vector(line), _distance(line['start'], line['end'])
        return any(abs(sum(a * b for a, b in zip(vector, axis)))
                   / (length * axis_length) <= angular_limit
                   for axis, axis_length in axes)

    spars = [line for line in lines
             if line['index'] not in (chord['index'], horizontal['index'])
             and perpendicular_to_axis(line)
             and _intersect_interior(chord, line, point_tolerance)
             and _intersect_interior(horizontal, line, point_tolerance)
             and _spans_outline(line, lines,
                                {chord['index'], horizontal['index'], line['index']},
                                point_tolerance)]
    spar = _one(spars, '桁中心線')
    roles = {'chord': chord['index'], 'horizontal': horizontal['index'], 'spar': spar['index']}
    # Do not discard linked/hidden candidates to manufacture uniqueness.
    for line in (chord, horizontal, spar):
        if line['reference'] or line['linked'] or line['centerline'] or not line['visible']:
            raise DetectionError(f'候補の線{line["index"] + 1}が参照・リンク・センターライン・非表示のため変更できません。')
    if not _has_two_remaining_paths(lines, set(roles.values()), leading, trailing, point_tolerance):
        raise DetectionError('3本を除いたポリラインが前後端を2経路で結ぶことを確認できません。外周保護のため中止します。')
    return roles
