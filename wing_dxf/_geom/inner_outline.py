"""Read-only inner-outline recognition from Fusion profile boundary intervals.

No line count, area, size, length ratio, or stored index defines the outline.
The outer contour is the unique endpoint-connected simple cycle containing
both ends of the recognized chord. The inner cycle must be strictly inside it,
contain the chord/spar intersection, and pass through both stringer endpoints,
the leading slot cap and the trailing support apex. Known guide boundaries are removed virtually
by joining their adjacent profile faces. Other dividers are never guessed away.

Source entities and the exact contributing intervals are returned separately.
Geometry is not split, snapped, simplified, converted, or fixed by this module.
"""
from collections import defaultdict
import importlib.util
import math
from pathlib import Path

_profile_spec = importlib.util.spec_from_file_location(
    '_outline_profile_geometry', Path(__file__).with_name('profile_geometry.py'))
_profile_geometry = importlib.util.module_from_spec(_profile_spec)
_profile_spec.loader.exec_module(_profile_geometry)


class DetectionError(ValueError):
    pass


def _require(test, message):
    if not test:
        raise DetectionError(message)


def _xyz(point):
    _require(isinstance(point, (list, tuple)) and len(point) == 3
             and all(type(v) in (int, float) and math.isfinite(v) for v in point),
             '輪郭座標が不正です。')
    return tuple(point)


def _vector(a, b):
    return tuple(y - x for x, y in zip(a, b))


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _parameter(point, a, b, tolerance):
    v, d = _vector(a, b), _vector(a, point)
    length = math.dist(a, b)
    if abs(_cross(v, d)) / length > tolerance or abs(point[2] - a[2]) > tolerance:
        return None
    t = sum(x*y for x, y in zip(v, d)) / length**2
    return t if -tolerance/length <= t <= 1 + tolerance/length else None


class _Vertices:
    def __init__(self, tolerance):
        self.points, self.members, self.tolerance = [], [], tolerance

    def add(self, point):
        matches = [i for i, cluster in enumerate(self.members)
                   if any(math.dist(p,point) <= self.tolerance for p in cluster)]
        _require(len(matches) <= 1, '許容差内の輪郭接続が曖昧です。')
        if matches:
            i = matches[0]
            _require(all(math.dist(p,point) <= self.tolerance for p in self.members[i]),
                     '許容差を超える輪郭端点を同一頂点にできません。')
            if point not in self.members[i]:
                self.members[i].append(point)
            return i
        self.points.append(point)
        self.members.append([point])
        return len(self.points)-1


def _point_location(point, segments, tolerance):
    """Return 0 on boundary, 1 inside, -1 outside; preserves concave recesses."""
    inside = False
    for segment in segments:
        a, b = segment['start'], segment['end']
        if _parameter(point, a, b, tolerance) is not None:
            return 0
        if (a[1] > point[1]) != (b[1] > point[1]):
            x = a[0] + (point[1]-a[1]) * (b[0]-a[0]) / (b[1]-a[1])
            if point[0] < x:
                inside = not inside
    return 1 if inside else -1


def _intersects(first, second, tolerance):
    a,b,c,d = first['start'],first['end'],second['start'],second['end']
    if any(max(min(a[k],b[k]), min(c[k],d[k])) > min(max(a[k],b[k]),max(c[k],d[k])) + tolerance
           for k in (0,1)):
        return False
    v,w,delta = _vector(a,b),_vector(c,d),_vector(a,c)
    den = _cross(v,w)
    if abs(den) <= tolerance**2:
        return (any(_parameter(p,a,b,tolerance) is not None for p in (c,d))
                or any(_parameter(p,c,d,tolerance) is not None for p in (a,b)))
    t,u = _cross(delta,w)/den, _cross(delta,v)/den
    return (-tolerance/math.dist(a,b) <= t <= 1+tolerance/math.dist(a,b)
            and -tolerance/math.dist(c,d) <= u <= 1+tolerance/math.dist(c,d))


def _simple(segments, tolerance):
    for i, first in enumerate(segments):
        for j in range(i+1, len(segments)):
            if j == i+1 or (i == 0 and j == len(segments)-1):
                continue
            if _intersects(first, segments[j], tolerance):
                return False
    return True


def _join_source_intervals(cycle, tolerance):
    """Undo profile subdivisions only; never merge different source entities."""
    start = next(i for i,s in enumerate(cycle) if s['line'] != cycle[i-1]['line'])
    result = []
    for segment in cycle[start:] + cycle[:start]:
        if result and result[-1]['line'] == segment['line']:
            previous = result[-1]
            _require(math.dist(previous['end'],segment['start']) <= tolerance
                     and (previous['t_end']-previous['t_start'])*(segment['t_end']-segment['t_start']) > 0,
                     '同じ元線の隣接区間が連続していません。')
            previous.update(end=segment['end'],t_end=segment['t_end'])
        else:
            result.append(dict(segment))
    return result


def _closed_core(edges):
    """Peel endpoint branches for the exterior-cycle search only.

    An edge incident to a degree-one vertex cannot belong to a closed cycle.
    Iterating that proof retains exactly the graph's 2-core; it never joins a
    gap, removes a cycle, changes a source entity or ignores a profile divider.
    The caller still checks every original ordinary endpoint is inside/on the
    selected exterior, and interior profile reconstruction remains strict.
    """
    remaining = dict(edges)
    incident = defaultdict(set)
    for key, edge in remaining.items():
        for node in edge['nodes']:
            incident[node].add(key)
    pending = [node for node, keys in incident.items() if len(keys) < 2]
    while pending:
        node = pending.pop()
        for key in tuple(incident[node]):
            edge = remaining.pop(key)
            for endpoint in edge['nodes']:
                incident[endpoint].remove(key)
                if len(incident[endpoint]) == 1:
                    pending.append(endpoint)
    return remaining


def _cycles(edges, vertices):
    """Trace closed components only; degree is a topology test, not a size rule."""
    adj = defaultdict(list)
    for key, edge in edges.items():
        a,b = edge['nodes']
        adj[a].append((b,key)); adj[b].append((a,key))
    seen, result = set(), []
    for start in adj:
        if start in seen:
            continue
        todo, nodes, keys = [start], set(), set()
        while todo:
            a = todo.pop()
            if a in nodes:
                continue
            nodes.add(a); seen.add(a)
            for b,key in adj[a]:
                keys.add(key)
                if b not in nodes:
                    todo.append(b)
        if not all(len(adj[a]) == 2 for a in nodes):
            continue
        start = min(nodes, key=lambda a:vertices.points[a])
        ordered, current, previous_key = [], start, None
        while True:
            options = [(b,key) for b,key in adj[current] if key != previous_key]
            b,key = min(options, key=lambda item:vertices.points[item[0]])
            record = dict(edges[key])
            if record['nodes'][0] != current:
                record['start'],record['end'] = record['end'],record['start']
                record['t_start'],record['t_end'] = record['t_end'],record['t_start']
            ordered.append(record)
            previous_key,current = key,b
            if current == start:
                break
            _require(len(ordered) <= len(keys), '輪郭追跡が閉じません。')
        if _simple(ordered, vertices.tolerance):
            result.append((frozenset(keys),ordered))
    return result


def _source_edge(line, vertices):
    a,b = vertices.add(line['start']), vertices.add(line['end'])
    return dict(line=line['index'], start=line['start'],end=line['end'],
                t_start=0.,t_end=1.,nodes=(a,b))


def _trailing_apex(lines, guide, excluded, tolerance):
    ends = []
    for point in (guide['start'],guide['end']):
        candidates = []
        for line in lines:
            if line['index'] in excluded or line['construction']:
                continue
            for a,b in ((line['start'],line['end']),(line['end'],line['start'])):
                if math.dist(point,a) <= tolerance:
                    candidates.append(b)
        ends.append(candidates)
    vertices = _Vertices(tolerance)
    for a in ends[0]:
        for b in ends[1]:
            if math.dist(a,b) <= tolerance:
                vertices.add(a)
    _require(len(vertices.points) == 1, '後縁側の支持辺の共通頂点を一意に確認できません。')
    return vertices.points[0]


def _leading_slot_anchor(lines, horizontal, chord, interior_anchor, excluded, tolerance):
    """Recognize the front slot centerline and its normal cap, without size rules.

    This drawing convention must be present. Missing/ambiguous slots stop
    recognition rather than allowing a front partition to replace the outline.
    """
    shared = [p for p in (chord['start'],chord['end'])
              if any(math.dist(p,q) <= tolerance for q in (horizontal['start'],horizontal['end']))]
    _require(len(shared) == 1, '翼弦・水平線の共通前縁端を確認できません。')
    leading = shared[0]
    far = max((horizontal['start'],horizontal['end']),key=lambda p:math.dist(p,leading))
    h = _vector(leading,far)
    length = math.dist(leading,far)
    direction = tuple(v/length for v in h)
    def projection(p):
        return sum(v*w for v,w in zip(_vector(leading,p),direction))
    limit = projection(interior_anchor)
    ordinary = [l for l in lines if l['index'] not in excluded and not l['construction']]
    spans = []
    for line in ordinary:
        a,b = line['start'],line['end']
        if not all(_parameter(p,leading,far,tolerance) is not None for p in (a,b)):
            continue
        a,b = sorted((a,b),key=projection)
        if tolerance < projection(a) < projection(b) < limit-tolerance:
            spans.append((projection(a),projection(b),a,b))
    groups = []
    for span in sorted(spans):
        if groups and span[0] <= groups[-1][1]+tolerance:
            _require(span[0] >= groups[-1][1]-tolerance, '前縁スロットの中心線が重複しています。')
            groups[-1] = (groups[-1][0],span[1],groups[-1][2],span[3])
        else:
            groups.append(span)
    candidates = _Vertices(tolerance)
    for _,_,_,tip in groups:
        sides = set()
        for line in ordinary:
            a,b = line['start'],line['end']
            if _parameter(tip,a,b,tolerance) is None:
                continue
            v = _vector(a,b)
            if abs(sum(x*y for x,y in zip(v,direction))) > tolerance:
                continue
            for p in (a,b):
                value = _cross(direction,_vector(tip,p))
                if abs(value) > tolerance:
                    sides.add(1 if value > 0 else -1)
        if sides == {-1,1}:
            candidates.add(tip)
    _require(len(candidates.points) == 1, '前縁スロットの中心線と奥の壁を一意に確認できません。')
    return candidates.points[0]


def detect_inner_outline(lines, profiles, guides, tolerance, additional_guides=()):
    """Return exact ordered intervals and source indices, without modifying input."""
    _require(type(tolerance) in (int,float) and math.isfinite(tolerance) and tolerance > 0,
             '輪郭の許容差が不正です。')
    _require(set(guides) == {'chord','horizontal','spar','stringer','trailing'}
             and all(type(i) is int for i in guides.values()) and len(set(guides.values())) == 5,
             '先に補助線5種類を一意に認識してください。')
    normalized = []
    for source in lines:
        _require(isinstance(source,dict) and type(source.get('index')) is int, '元線の番号が不正です。')
        line = dict(source, start=_xyz(source['start']), end=_xyz(source['end']))
        _require(all(type(line.get(flag)) is bool for flag in ('construction','is2D','visible','reference','linked','centerline')),
                 '元線の状態を確認できません。')
        _require(line['is2D'] and all(abs(p[2]) <= tolerance for p in (line['start'],line['end']))
                 and math.dist(line['start'],line['end']) > tolerance, '元線の平面・長さが不正です。')
        normalized.append(line)
    by = {l['index']:l for l in normalized}
    _require(len(by) == len(normalized) and set(guides.values()) <= set(by), '元線の番号が重複または欠落しています。')
    additional_guides = set(additional_guides)
    _require(all(type(i) is int and i in by and i not in guides.values() for i in additional_guides),
             '追加境界線の除外指定が不正です。')
    excluded = set(guides.values()) | additional_guides
    chord, spar, stringer = [by[guides[k]] for k in ('chord','spar','stringer')]
    vertices = _Vertices(tolerance)
    edges = {l['index']:_source_edge(l,vertices) for l in normalized
             if l['index'] not in excluded and not l['construction']}
    outer_candidates = [cycle for _,cycle in _cycles(_closed_core(edges),vertices)
                        if all(_point_location(p,cycle,tolerance) == 0 for p in (chord['start'],chord['end']))]
    _require(len(outer_candidates) == 1, '翼弦の両端につながる外側輪郭を一意に確認できません。')
    outer = outer_candidates[0]
    outer_ids = {s['line'] for s in outer}
    _require(all(_point_location(p,outer,tolerance) >= 0 for l in normalized
                 if l['index'] not in excluded and not l['construction'] for p in (l['start'],l['end'])),
             '外側輪郭の外に別の通常線があります。複数翼・別図形を除いて確認してください。')
    anchors = [stringer['start'],stringer['end'],_trailing_apex(normalized,by[guides['trailing']],excluded,tolerance)]
    v,w,delta = _vector(chord['start'],chord['end']), _vector(spar['start'],spar['end']), _vector(chord['start'],spar['start'])
    den = _cross(v,w)
    _require(abs(den) > tolerance**2, '翼弦と桁中心線の交点を確認できません。')
    t = _cross(delta,w)/den
    inside_anchor = tuple(a+t*b for a,b in zip(chord['start'],v))
    leading_anchor = _leading_slot_anchor(normalized,by[guides['horizontal']],chord,inside_anchor,excluded,tolerance)
    anchors.append(leading_anchor)

    # Merge only faces separated by the five already recognized guide lines.
    vertices = _Vertices(tolerance)
    occurrences, records, geometric_owner = defaultdict(list), {}, {}
    for face,profile in enumerate(profiles):
        for loop in profile:
            for curve in loop['curves']:
                if 'line' not in curve:
                    continue  # Nonlinear holes cannot become a polyline outer boundary.
                index = curve['line']
                _require(index in by, 'プロファイルの参照元線がありません。')
                line = by[index]
                _require(not line['construction'], 'プロファイルが現在の線種と一致しません。読み取り直してください。')
                a,b = _xyz(curve['start']),_xyz(curve['end'])
                _require(math.dist(a,b) > tolerance, 'ゼロ長のプロファイル区間です。')
                ta,tb = (_parameter(p,line['start'],line['end'],tolerance) for p in (a,b))
                _require(ta is not None and tb is not None, 'プロファイル区間が元線上にありません。')
                na,nb = vertices.add(a),vertices.add(b)
                geom = tuple(sorted((na,nb)))
                _require(geom not in geometric_owner or geometric_owner[geom] == index,
                         '異なる元線のプロファイル区間が重なっています。')
                geometric_owner[geom] = index
                key = (index,*geom)
                occurrences[key].append(face)
                records[key] = dict(line=index,start=a,end=b,t_start=ta,t_end=tb,nodes=(na,nb))
    parent = list(range(len(profiles)+1))
    outside = len(profiles)
    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]; i = parent[i]
        return i
    def union(a,b):
        parent[root(a)] = root(b)
    for key,faces in occurrences.items():
        _require(len(faces) <= 2, 'プロファイル境界が3回以上重複しています。')
        if key[0] in excluded:
            union(faces[0],faces[1] if len(faces) == 2 else outside)
    grouped = defaultdict(dict)
    for key,faces in occurrences.items():
        if key[0] in excluded:
            continue
        groups = [root(face) for face in faces]
        if len(groups) == 2 and groups[0] == groups[1]:
            continue
        for group in groups:
            if group != root(outside):
                grouped[group][key] = records[key]

    candidates = {}
    for group,group_edges in grouped.items():
        for signature,cycle in _cycles(group_edges,vertices):
            if any(s['line'] in outer_ids for s in cycle):
                continue
            if not all(_point_location(p,cycle,tolerance) == 0 for p in anchors):
                continue
            if _point_location(inside_anchor,cycle,tolerance) != 1:
                continue
            if not all(_point_location(p,outer,tolerance) == 1 for s in cycle for p in (s['start'],s['end'])):
                continue
            if any(_intersects(a,b,tolerance) for a in cycle for b in outer):
                continue
            candidates[signature] = cycle
    _require(len(candidates) == 1,
             f'窪みの接続点と後縁頂点を通る内側輪郭が{len(candidates)}候補です。内部の未指定仕切り・欠損・複数輪郭を確認してください。')
    cycle = _join_source_intervals(next(iter(candidates.values())), tolerance)
    cycle, readback = _profile_geometry.canonical_junctions(cycle, by, tolerance)
    source_indices = sorted({s['line'] for s in cycle})
    _require(all(not (by[i]['reference'] or by[i]['linked'] or by[i]['centerline']) and by[i]['visible'] for i in source_indices),
             '内側輪郭に参照・リンク・センターライン・非表示の元線があります。')
    partial = sorted({s['line'] for s in cycle
                      if min(s['t_start'],s['t_end'])*math.dist(by[s['line']]['start'],by[s['line']]['end']) > tolerance
                      or (1-max(s['t_start'],s['t_end']))*math.dist(by[s['line']]['start'],by[s['line']]['end']) > tolerance})
    def public(segment):
        return {k:v for k,v in segment.items() if k != 'nodes'}
    return dict(source_indices=source_indices, segments=[public(s) for s in cycle],
                partial_source_indices=partial, outer_segments=[public(s) for s in outer],
                connection_anchors=anchors, interior_anchor=inside_anchor,
                segment_count=len(cycle), source_count=len(source_indices),
                profile_vertex_readback=readback,
                tolerance_cm=tolerance, units='cm', geometry_changed=False,
                recognition_basis='containment_and_connections_only')


def render_svg(outline, offsets=None):
    """Exact interval preview. View scaling is unrelated to classification."""
    points = [p for s in outline['outer_segments'] for p in (s['start'],s['end'])]
    xmin,xmax = min(p[0] for p in points),max(p[0] for p in points)
    ymin,ymax = min(p[1] for p in points),max(p[1] for p in points)
    scale = min(1320/(xmax-xmin),270/(ymax-ymin))
    def xy(p):
        return f'{40+(p[0]-xmin)*scale:.7f},{365-(p[1]-ymin)*scale:.7f}'
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="1400" height="420" viewBox="0 0 1400 420">',
             '<rect width="1400" height="420" fill="#101c2b"/>',
             '<text x="40" y="30" fill="white" font-family="sans-serif" font-size="19">Inner airfoil contour — exact source intervals</text>',
             '<text x="40" y="55" fill="#c2cedb" font-family="sans-serif" font-size="15">Orange: inner contour including recesses / Grey: outer contour</text>']
    groups = [(outline['outer_segments'],'#718198',1.2),(outline['segments'],'#ffb454',2.4)]
    if offsets:
        groups.append((offsets['segments'],'#70dfbc',2.4))
        parts.append('<text x="40" y="78" fill="#70dfbc" font-family="sans-serif" font-size="15">Green: parallel lines, 20 mm each side of the aft stringer</text>')
    for segments,color,width in groups:
        parts.append(f'<g fill="none" stroke="{color}" stroke-width="{width}" stroke-linejoin="round">')
        for segment in segments:
            parts.append(f'<polyline points="{xy(segment["start"])} {xy(segment["end"])}"/>')
        parts.append('</g>')
    parts.append('</svg>')
    return '\n'.join(parts)
