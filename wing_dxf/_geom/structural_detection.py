"""Detect the two structural guides in a master sketch.

This is a pure, read-only detector for one coordinate convention, not a general
airfoil classifier. Points and tolerance are in cm; negative X is the leading
side and positive X is the trailing side. Global endpoint X span supplies the
scale, without identifying the aerodynamic chord or choosing a longest line.

The confirmed stringer guide joins the exact midpoints of two short transverse
edges. Its endpoints are in the 50-80% X-span region (the confirmed line is near
60%, not 70%); length is 3-20% of span, and direction is within 20 degrees of Y.
The supporting edges are within 30 degrees of X, at most 2% of span, and at
most one quarter of the guide length.

The trailing guide is within 20 degrees of Y, in the final 20% of X span, and
has length 0.5-5% of span. Each endpoint must join one full, longer side of a
triangle with a common posterior apex: each side is at least 2.5 times the
guide length and 3% of span, and the apex is at least 2% of span farther aft.
These bounds distinguish the confirmed 9.9 mm base from nearby 2 mm edges;
they are explicit initial-version limits, not universal engineering rules.

Each guide and each supporting edge must be a single source line. Candidate
construction state, supplied length, constraints, order, and index values do
not define roles. Geometry is resolved before checking editability, so an
unsafe or duplicate candidate cannot silently disappear from consideration.
Supporting structural edges must remain normal geometry. Uncertainty raises
DetectionError; input is never changed and no Fusion API is imported.
"""

import math


class DetectionError(ValueError):
    """The confirmed structural arrangement cannot be resolved safely."""


_VERTICAL_LIMIT = math.sin(math.radians(20.0))
_HORIZONTAL_LIMIT = math.sin(math.radians(30.0))
_FLAGS = ('construction', 'reference', 'linked', 'centerline', 'is2D', 'visible')


def _normalized_lines(lines, tolerance):
    if (isinstance(tolerance, bool) or not isinstance(tolerance, (int, float))
            or not math.isfinite(tolerance) or tolerance <= 0):
        raise DetectionError('点の許容差は正の有限値（cm）が必要です。')
    try:
        sources = list(lines)
    except TypeError as error:
        raise DetectionError('直線データを列挙できません。') from error
    if not sources:
        raise DetectionError('直線データがありません。')

    result, seen = [], set()
    for source in sources:
        if not isinstance(source, dict):
            raise DetectionError('直線データの形式が不正です。')
        index = source.get('index')
        if type(index) is not int or index in seen:
            raise DetectionError('線のindexが不正、または重複しています。')
        seen.add(index)
        points = []
        for name in ('start', 'end'):
            point = source.get(name)
            if (not isinstance(point, (list, tuple)) or len(point) != 3
                    or any(isinstance(v, bool) or not isinstance(v, (int, float))
                           or not math.isfinite(v) for v in point)):
                raise DetectionError(f'線index {index}の座標が不正です。')
            points.append(tuple(point))
        if any(type(source.get(flag)) is not bool for flag in _FLAGS):
            raise DetectionError(f'線index {index}の状態を確認できません。')
        if not source['is2D'] or any(abs(p[2]) > tolerance for p in points):
            raise DetectionError(f'線index {index}はスケッチ平面上の2D直線ではありません。')
        if source.get('isValid') is False:
            raise DetectionError(f'線index {index}は無効です。')
        length = math.dist(*points)
        if not math.isfinite(length) or length <= tolerance:
            raise DetectionError(f'線index {index}の長さが不正、または許容差以下です。')
        record = dict(source)
        record.update(start=points[0], end=points[1], length=length)
        result.append(record)
    return result


def _midpoint(line):
    return tuple(a + (b - a) / 2 for a, b in zip(line['start'], line['end']))


def _near_vertical(line):
    return abs(line['end'][0] - line['start'][0]) / line['length'] <= _VERTICAL_LIMIT


def _near_horizontal(line):
    return abs(line['end'][1] - line['start'][1]) / line['length'] <= _HORIZONTAL_LIMIT


def _one(candidates, label):
    if len(candidates) != 1:
        indices = ', '.join(str(line['index']) for line, _ in candidates)
        raise DetectionError(f'{label}候補は{len(candidates)}本です。1本に確定できません。'
                             + (f' index: {indices}' if indices else ''))
    return candidates[0]


def _other_endpoint(line, point, tolerance):
    matches = [math.dist(line[key], point) <= tolerance for key in ('start', 'end')]
    if all(matches):
        raise DetectionError('短い線の両端が許容差内にあり、接続が曖昧です。')
    if matches[0]:
        return line['end']
    if matches[1]:
        return line['start']
    return None


def _stringer_candidates(lines, minimum, span, tolerance):
    candidates = []
    midpoints = [(line, _midpoint(line)) for line in lines]
    for line in lines:
        if (not _near_vertical(line) or not .03 * span <= line['length'] <= .20 * span
                or not all(.50 <= (p[0] - minimum) / span <= .80
                           for p in (line['start'], line['end']))):
            continue
        matches = [[edge for edge, midpoint in midpoints
                    if edge['index'] != line['index']
                    and math.dist(point, midpoint) <= tolerance]
                   for point in (line['start'], line['end'])]
        if not all(matches):
            continue
        if any(len(edges) != 1 for edges in matches):
            raise DetectionError(f'線index {line["index"]}の中点基準辺が重複または曖昧です。')
        supports = [edges[0] for edges in matches]
        if supports[0]['index'] == supports[1]['index']:
            raise DetectionError('上下の中点基準が同じ線になっています。')
        if all(_near_horizontal(edge)
               and edge['length'] <= min(.02 * span, line['length'] / 4)
               for edge in supports):
            candidates.append((line, supports))
    return candidates


def _trailing_candidates(lines, minimum, span, tolerance):
    candidates = []
    for line in lines:
        if (not _near_vertical(line) or not .005 * span <= line['length'] <= .05 * span
                or not all(.80 <= (p[0] - minimum) / span <= 1.0
                           for p in (line['start'], line['end']))):
            continue
        attached = []
        aft_x = max(line['start'][0], line['end'][0]) + .02 * span
        for point in (line['start'], line['end']):
            sides = []
            for edge in lines:
                if edge['index'] == line['index']:
                    continue
                far = _other_endpoint(edge, point, tolerance)
                if (far is not None and far[0] >= aft_x
                        and edge['length'] >= max(2.5 * line['length'], .03 * span)):
                    sides.append((edge, far))
            attached.append(sides)
        pairs = [(first, second)
                 for first, apex_a in attached[0]
                 for second, apex_b in attached[1]
                 if first['index'] != second['index']
                 and math.dist(apex_a, apex_b) <= tolerance]
        if len(pairs) > 1:
            raise DetectionError(f'線index {line["index"]}の後方収束辺が重複または曖昧です。')
        if pairs:
            candidates.append((line, list(pairs[0])))
    return candidates


def _overlaps(first, second, tolerance):
    """Positive-length collinear overlap; endpoint-only contact is permitted."""
    start, end, length = first['start'], first['end'], first['length']
    unit = tuple((b - a) / length for a, b in zip(start, end))
    distances = []
    for point in (second['start'], second['end']):
        along = sum((p - a) * u for p, a, u in zip(point, start, unit))
        closest = tuple(a + along * u for a, u in zip(start, unit))
        if math.dist(point, closest) > tolerance:
            return False
        distances.append(along)
    lower, upper = sorted(distances)
    return min(length, upper) - max(0, lower) > tolerance


def _check_selected(lines, guides, supports, tolerance):
    selected = {line['index']: line for line in guides + supports}
    for line in selected.values():
        if (line['reference'] or line['linked'] or line['centerline']
                or not line['visible']):
            raise DetectionError(f'候補または基準辺index {line["index"]}が'
                                 '参照・リンク・センターライン・非表示のため停止します。')
        for other in lines:
            if (line['index'] != other['index']
                    and (_overlaps(line, other, tolerance)
                         or _overlaps(other, line, tolerance))):
                raise DetectionError(f'候補または基準辺index {line["index"]}と'
                                     f'index {other["index"]}が重複・重なっています。')
    if any(line['construction'] for line in supports):
        raise DetectionError('ストリンガー辺または後縁の収束辺がconstructionのため停止します。')


def detect_structural_guides(lines, tolerance):
    """Return {'stringer': index, 'trailing': index}, or raise DetectionError.

Accepts the ``lines`` records exported to sketch0-master2-inspection.json.
Indices identify source records; they need not be consecutive or ordered.
The caller must revalidate live entities and preserve all other curves before
writing. This function neither fixes geometry nor changes construction flags.
"""
    records = _normalized_lines(lines, tolerance)
    minimum = min(p[0] for line in records for p in (line['start'], line['end']))
    maximum = max(p[0] for line in records for p in (line['start'], line['end']))
    span = maximum - minimum
    if not math.isfinite(span) or span <= 100 * tolerance:
        raise DetectionError('X方向の幅が不正、または不足しています。')

    stringer, stringer_edges = _one(
        _stringer_candidates(records, minimum, span, tolerance), 'ストリンガー中点結線')
    trailing, trailing_edges = _one(
        _trailing_candidates(records, minimum, span, tolerance), '後縁補助線')
    if stringer['index'] == trailing['index']:
        raise DetectionError('2つの役割が同じ線になっています。')
    _check_selected(records, [stringer, trailing], stringer_edges + trailing_edges, tolerance)
    return {'stringer': stringer['index'], 'trailing': trailing['index']}
