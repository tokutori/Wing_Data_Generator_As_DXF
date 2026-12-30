"""Remove only measured surplus text-frame LINEs from the owned ASCII DXF.

This is deliberately not a general DXF sanitizer. It supports our R2010 writer's
planar LINE/CIRCLE/SPLINE entities, optionally with LINE frame entities inserted.
Every expected outline, hole and glyph must be found with its layer before any
removal. A frame coinciding with a glyph therefore leaves the expected number
of glyph copies. Unrelated entities are retained byte for byte; unsupported
entities and damaged pair/section/geometry definitions are rejected. Metadata
tables are retained as written, not validated as a general AutoCAD database.

Entity geometry follows Autodesk's DXF reference:
https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-DXF/files/GUID-FCEF5726-53AE-4C43-B4EA-C84EB8686A66.htm
https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-DXF/files/GUID-8663262B-222C-414D-B133-4A8506A27C18.htm
https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-DXF/files/GUID-E1F884F8-AA90-4864-A215-3182D47A9C74.htm
"""

import math


class FrameCleanupError(ValueError):
    pass


def _require(condition, message):
    if not condition:
        raise FrameCleanupError(message)


def _finite(value):
    _require(type(value) in (int, float) and math.isfinite(value),
             'DXFの座標または曲線定義が有限の数ではありません。')
    return float(value)


def _point(values, tolerance):
    _require(isinstance(values, (list, tuple)) and len(values) == 3,
             'DXFの座標は3成分である必要があります。')
    result = [_finite(value) for value in values]
    _require(abs(result[2]) <= tolerance, 'このDXF後処理はスケッチXY平面上の図形に限定します。')
    return result


def _record(value, tolerance, frame=False):
    _require(isinstance(value, dict), 'DXFの期待図形・文字枠の定義が不正です。')
    kind = value.get('type')
    _require(kind in ('LINE', 'CIRCLE', 'SPLINE') and (not frame or kind == 'LINE'),
             'DXFの期待図形・文字枠に未対応の形式があります。')
    layer = value.get('layer')
    _require(frame or isinstance(layer, str) and bool(layer), 'DXFの期待図形のlayerがありません。')
    result = dict(type=kind, layer=layer)
    if kind == 'LINE':
        result.update(start=_point(value.get('start'), tolerance),
                      end=_point(value.get('end'), tolerance))
        _require(math.dist(result['start'], result['end']) > tolerance,
                 'DXFの期待図形・文字枠にゼロ長のLINEがあります。')
    elif kind == 'CIRCLE':
        result.update(center=_point(value.get('center'), tolerance), radius=_finite(value.get('radius')))
        _require(result['radius'] > tolerance, 'DXFの円の半径が不正です。')
    else:
        degree = value.get('degree')
        controls, knots, weights = value.get('points'), value.get('knots'), value.get('weights')
        _require(type(degree) is int and degree >= 1 and isinstance(controls, (list, tuple))
                 and isinstance(knots, (list, tuple)) and isinstance(weights, (list, tuple)),
                 'DXFのNURBS定義が不正です。')
        controls = [_point(point, tolerance) for point in controls]
        knots, weights = [_finite(v) for v in knots], [_finite(v) for v in weights]
        _require(len(controls) > degree and len(knots) == len(controls) + degree + 1
                 and all(a <= b for a, b in zip(knots, knots[1:]))
                 and knots[degree] < knots[-degree-1], 'DXFのNURBSの次数・ノット・制御点数が不正です。')
        for key in ('rational', 'periodic', 'closed'):
            _require(type(value.get(key)) is bool, 'DXFのNURBSフラグが不正です。')
        _require((len(weights) == len(controls) and all(v > 0 for v in weights))
                 if value['rational'] else not weights, 'DXFのNURBS重みが不正です。')
        result.update(points=controls, degree=degree, knots=knots, weights=weights,
                      rational=value['rational'], periodic=value['periodic'], closed=value['closed'])
    return result


def _pairs(payload):
    _require(isinstance(payload, bytes) and bool(payload), 'DXF入力が空またはbytesではありません。')
    try:
        payload.decode('ascii')
    except UnicodeDecodeError as error:
        raise FrameCleanupError('この後処理は自前writerのASCII DXFに限定します。') from error
    _require(b'\x00' not in payload, 'DXFに不正なNUL文字があります。')
    lines = payload.splitlines(keepends=True)
    _require(len(lines) % 2 == 0, 'DXFのgroup codeと値の組が壊れています。')
    result = []
    for index in range(0, len(lines), 2):
        try:
            code = int(lines[index].strip())
        except ValueError as error:
            raise FrameCleanupError('DXFのgroup codeが整数ではありません。') from error
        _require(0 <= code <= 1071, 'DXFのgroup codeが対応範囲外です。')
        result.append((code, lines[index+1].rstrip(b'\r\n').decode('ascii'),
                       lines[index] + lines[index+1]))
    return result


def _sections(pairs):
    sections, position, eof = {}, 0, False
    while position < len(pairs):
        code, value, _ = pairs[position]
        if code == 0 and value == 'EOF':
            _require(position == len(pairs)-1, 'DXFのEOF後に余分なデータがあります。')
            eof = True
            break
        _require(code == 0 and value == 'SECTION' and position+1 < len(pairs)
                 and pairs[position+1][0] == 2, 'DXFのSECTION定義が壊れています。')
        name = pairs[position+1][1]
        _require(name in ('HEADER', 'TABLES', 'BLOCKS', 'ENTITIES', 'OBJECTS') and name not in sections,
                 'DXFに未対応または重複したSECTIONがあります。')
        start = position+2
        position = start
        while position < len(pairs) and pairs[position][:2] != (0, 'ENDSEC'):
            _require(pairs[position][:2] not in ((0, 'SECTION'), (0, 'EOF')),
                     'DXFのSECTIONが閉じられていません。')
            position += 1
        _require(position < len(pairs), 'DXFにENDSECがありません。')
        sections[name] = (start, position)
        position += 1
    _require(eof and 'HEADER' in sections and 'ENTITIES' in sections,
             'DXFのHEADER・ENTITIES・EOFを確認できません。')
    start, end = sections['HEADER']
    header = {}
    for position in range(start, end):
        if pairs[position][0] == 9:
            _require(position+1 < end, 'DXFのHEADER変数が壊れています。')
            name = pairs[position][1]
            _require(name not in header, 'DXFのHEADER変数が重複しています。')
            header[name] = pairs[position+1][:2]
    _require(header.get('$ACADVER') == (1, 'AC1024') and header.get('$INSUNITS') == (70, '4'),
             'この後処理はmmのASCII DXF R2010に限定します。')
    return sections['ENTITIES']


def _single(fields, code, default=None):
    values = fields.get(code, [])
    _require(len(values) <= 1, 'DXF図形の単一値group codeが重複しています。')
    if not values:
        _require(default is not None, 'DXF図形に必要なgroup codeがありません。')
        return default
    return values[0]


def _numeric(value, integer=False):
    try:
        result = int(value) if integer else float(value)
    except (ValueError, TypeError) as error:
        raise FrameCleanupError('DXF図形の数値group codeが不正です。') from error
    return result if integer else _finite(result)


def _entity(pairs, start, end, tolerance):
    kind = pairs[start][1]
    _require(kind in ('LINE', 'CIRCLE', 'SPLINE'),
             'この後処理は自前writerのLINE・CIRCLE・SPLINEに限定します。')
    fields = {}
    for code, value, _ in pairs[start+1:end]:
        fields.setdefault(code, []).append(value)
    metadata = {5, 6, 8, 39, 48, 60, 62, 67, 100, 102, 330, 360, 370, 390,
                410, 420, 430, 440, 999, 210, 220, 230}
    geometry_codes = {'LINE': {10, 20, 30, 11, 21, 31},
                      'CIRCLE': {10, 20, 30, 40},
                      'SPLINE': {10, 20, 30, 40, 41, 70, 71, 72, 73, 74}}[kind]
    _require(set(fields) <= metadata | geometry_codes,
             '自前writer以外のDXF図形定義が含まれています。')
    subclasses = fields.get(100, [])
    expected_subclass = {'LINE': 'AcDbLine', 'CIRCLE': 'AcDbCircle', 'SPLINE': 'AcDbSpline'}[kind]
    _require(subclasses == ['AcDbEntity', expected_subclass], 'DXF図形のR2010 subclass定義が不正です。')
    result = dict(type=kind, layer=_single(fields, 8))

    def point(code):
        return [_numeric(_single(fields, code+offset)) for offset in (0, 10, 20)]

    _require(_numeric(_single(fields, 39, '0')) == 0., '厚み付きDXF図形には対応しません。')
    if kind == 'LINE':
        result.update(start=point(10), end=point(11))
    elif kind == 'CIRCLE':
        normal = [_numeric(_single(fields, code, default))
                  for code, default in ((210, '0'), (220, '0'), (230, '1'))]
        _require(normal == [0., 0., 1.], '異なるOCS法線の円には対応しません。')
        result.update(center=point(10), radius=_numeric(_single(fields, 40)))
    else:
        flags = _numeric(_single(fields, 70), integer=True)
        degree = _numeric(_single(fields, 71), integer=True)
        count = _numeric(_single(fields, 73), integer=True)
        knot_count = _numeric(_single(fields, 72), integer=True)
        fit_count = _numeric(_single(fields, 74), integer=True)
        _require(flags & 8 and not flags & ~15 and fit_count == 0,
                 '自前writer以外のSPLINEフラグ・フィット点定義には対応しません。')
        normal = [_numeric(_single(fields, code, default))
                  for code, default in ((210, '0'), (220, '0'), (230, '1'))]
        _require(normal == [0., 0., 1.], '異なる法線のSPLINEには対応しません。')
        _require(all(len(fields.get(code, [])) == count for code in (10, 20, 30))
                 and len(fields.get(40, [])) == knot_count,
                 'SPLINEの宣言数とノット・制御点の個数が一致しません。')
        controls = [[_numeric(value) for value in point]
                    for point in zip(fields.get(10, []), fields.get(20, []), fields.get(30, []))]
        result.update(points=controls, degree=degree,
                      knots=[_numeric(value) for value in fields.get(40, [])],
                      weights=[_numeric(value) for value in fields.get(41, [])],
                      rational=bool(flags & 4), periodic=bool(flags & 2), closed=bool(flags & 1))
    result = _record(result, tolerance)
    # Expected records come from our writer, whose entities have no explicit
    # dashed style. Prefer that original representation if coincident frame
    # duplicates exist, without using style alone as a deletion criterion.
    linetype = _single(fields, 6, 'BYLAYER').upper()
    preference = (linetype not in ('BYLAYER', 'CONTINUOUS'),
                  len(fields.get(6, [])) + len(fields.get(62, [])), start)
    return dict(record=result, start=start, end=end, preference=preference)


def _same_point(first, second, tolerance):
    return math.dist(first, second) <= tolerance


def _same(first, second, tolerance, layer=True):
    if first['type'] != second['type'] or layer and first['layer'] != second['layer']:
        return False
    kind = first['type']
    if kind == 'LINE':
        return any(_same_point(first['start'], a, tolerance) and _same_point(first['end'], b, tolerance)
                   for a, b in ((second['start'], second['end']), (second['end'], second['start'])))
    if kind == 'CIRCLE':
        return (_same_point(first['center'], second['center'], tolerance)
                and abs(first['radius']-second['radius']) <= tolerance)
    # Knots and weights are dimensionless. Their round-tripping is exact in our
    # .17g writer, so a distance tolerance must not relax these shape parameters.
    return (all(first[key] == second[key] for key in ('degree', 'knots', 'weights', 'rational', 'periodic', 'closed'))
            and len(first['points']) == len(second['points'])
            and all(_same_point(a, b, tolerance) for a, b in zip(first['points'], second['points'])))


def _protect(expected, entities, tolerance):
    """Maximum matching prevents greedy failure for close but distinct lines."""
    candidates = [sorted((index for index, entity in enumerate(entities)
                          if _same(record, entity['record'], tolerance)),
                         key=lambda index: entities[index]['preference']) for record in expected]
    assigned = {}

    def assign(expected_index, visited):
        for entity_index in candidates[expected_index]:
            if entity_index in visited:
                continue
            visited.add(entity_index)
            owner = assigned.get(entity_index)
            if owner is None or assign(owner, visited):
                assigned[entity_index] = expected_index
                return True
        return False

    for index in range(len(expected)):
        _require(assign(index, set()),
                 'DXFに期待した輪郭・穴・文字の図形が不足または変更されています。枠は削除しません。')
    return set(assigned)


def clean(payload, frames, expected_records, tolerance_mm=1e-6):
    """Return (DXF bytes, removed LINE count), preserving all expected geometry."""
    tolerance = _finite(tolerance_mm)
    _require(tolerance > 0., 'DXF後処理の許容差は正の値である必要があります。')
    _require(isinstance(frames, (list, tuple)) and isinstance(expected_records, (list, tuple)),
             'DXF後処理の文字枠・期待図形はlistである必要があります。')
    frames = [_record(frame, tolerance, frame=True) for frame in frames]
    expected = [_record(record, tolerance) for record in expected_records]
    pairs = _pairs(payload)
    start, end = _sections(pairs)
    entities, position = [], start
    while position < end:
        _require(pairs[position][0] == 0, 'DXFのENTITIES内の図形開始が壊れています。')
        first = position
        position += 1
        while position < end and pairs[position][0] != 0:
            position += 1
        entities.append(_entity(pairs, first, position, tolerance))
    protected = _protect(expected, entities, tolerance)
    removed = [entity for index, entity in enumerate(entities) if index not in protected
               and entity['record']['type'] == 'LINE'
               and any(_same(entity['record'], frame, tolerance, layer=False) for frame in frames)]
    indices = {index for entity in removed for index in range(entity['start'], entity['end'])}
    if not indices:
        return payload, 0
    return b''.join(raw for index, (_, _, raw) in enumerate(pairs) if index not in indices), len(removed)
