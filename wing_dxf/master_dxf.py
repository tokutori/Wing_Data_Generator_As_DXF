"""Master DXF in the companion tool's drawing rules (Issue #88).

The master DXF is drawn exactly as the companion tool draws its
Fusion sketch (``fusion_import.create_polyline``), in the plan's own
coordinate frame (spar-hole centre at the origin, angle of attack
applied): the main and offset outlines as closed LWPOLYLINEs, the
stringer-notch and leading-edge-slot inner sides, the offset step
links and the slot wall-extension links as LINEs, the chord line
and the spar/stringer perpendiculars as dashed LINEs, the stringer
marks as POINTs, and the spar and aluminium-pipe holes as CIRCLEs,
all on layer 0.  A DXF exported from the Fusion sketch therefore
carries the same entities.

Since the companion tool v1.32.0 the plan itself carries the
trailing straightening with the step and the step-extension
trailing links (Issues #83/#87), so nothing is added here.  The
master JSON and the secondary-structure pipeline are unchanged.
"""

import math

from .dat_port import _offset_loop

LAYER = '0'


def _clean_loop(points):
    cleaned = []
    for point in points:
        if not cleaned or point != cleaned[-1]:
            cleaned.append(point)
    if len(cleaned) > 1 and cleaned[0] == cleaned[-1]:
        cleaned.pop()
    return cleaned


def records_from_plan(plan, *, spar_diameter_mm, pipe_diameter_mm):
    """DXF entity records (millimetres) for a geometry plan."""
    def mm(point):
        return [point[0] * 10., point[1] * 10., 0.]

    def line(a, b, linetype=None):
        record = dict(type='LINE', layer=LAYER,
                      start=mm(a[:2]), end=mm(b[:2]))
        if linetype:
            record['linetype'] = linetype
        return record

    main_polyline = _clean_loop([(point[0], point[1])
                                 for point in plan.points])
    records = [dict(type='LWPOLYLINE', layer=LAYER, closed=True,
                    points=[mm(point) for point in main_polyline])]
    if plan.offset_points:
        records.append(dict(
            type='LWPOLYLINE', layer=LAYER, closed=True,
            points=[mm(point) for point in _offset_loop(plan)]))
    extra = []
    for quad in plan.stringer_notches:
        extra.extend(((quad[0], quad[1]), (quad[1], quad[2]),
                      (quad[2], quad[3])))
    if plan.leading_edge_notch:
        quad = plan.leading_edge_notch
        extra.extend(((quad[0], quad[1]), (quad[1], quad[2]),
                      (quad[2], quad[3])))
    extra.extend((a[:2], b[:2]) for a, b in plan.offset_step_links)
    extra.extend((a[:2], b[:2]) for a, b in plan.leading_edge_links)
    records.extend(line(a, b) for a, b in extra)
    # Construction geometry: Fusion exports it dashed.
    for segment in ((plan.chord_line, plan.spar_hole_perpendicular)
                    + tuple(plan.stringer_perpendiculars)):
        if segment:
            records.append(line(segment[0], segment[1],
                                linetype='DASHED'))
    for centre, diameter in ((plan.spar_hole_center, spar_diameter_mm),
                             (plan.pipe_hole_center, pipe_diameter_mm)):
        if centre and diameter:
            records.append(dict(type='CIRCLE', layer=LAYER,
                                center=mm(centre[:2]),
                                radius=diameter / 2.))
    for segment in plan.stringer_perpendiculars:
        records.append(dict(type='POINT', layer=LAYER,
                            point=mm(segment[1][:2])))
    return records


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError('DXFの座標・半径が有限の数ではありません。')
    return format(float(value) + 0., '.17g')


def encode_records(records):
    """Encode entity records as an R2010 ASCII DXF (millimetres)."""
    pairs = []
    handle = 0x100

    def fresh():
        nonlocal handle
        handle += 1
        return format(handle, 'X')

    def add(*items):
        pairs.extend(items)

    def point(code, values):
        for offset, value in zip((0, 10, 20), values):
            add((code + offset, _number(value)))

    add((0, 'SECTION'), (2, 'HEADER'),
        (9, '$ACADVER'), (1, 'AC1024'),
        (9, '$INSUNITS'), (70, '4'),
        (9, '$MEASUREMENT'), (70, '1'),
        (9, '$DWGCODEPAGE'), (3, 'ANSI_1252'),
        (9, '$HANDSEED'))
    seed_index = len(pairs)
    add((5, '0'), (0, 'ENDSEC'))
    add((0, 'SECTION'), (2, 'TABLES'),
        (0, 'TABLE'), (2, 'LTYPE'), (5, fresh()), (330, '0'),
        (100, 'AcDbSymbolTable'), (70, '3'))
    for name, description, elements in (
            ('BYBLOCK', '', ()),
            ('BYLAYER', '', ()),
            ('DASHED', 'Dashed __ __ __ __ __ __ __ __ __ __ __ __ __ _',
             (0.5, -0.25))):
        add((0, 'LTYPE'), (5, fresh()), (330, '0'),
            (100, 'AcDbSymbolTableRecord'),
            (100, 'AcDbLinetypeTableRecord'),
            (2, name), (70, '0'), (3, description), (72, '65'),
            (73, str(len(elements))),
            (40, _number(sum(abs(e) for e in elements))))
        for element in elements:
            add((49, _number(element)), (74, '0'))
    add((0, 'ENDTAB'),
        (0, 'TABLE'), (2, 'LAYER'), (5, fresh()), (330, '0'),
        (100, 'AcDbSymbolTable'), (70, '1'),
        (0, 'LAYER'), (5, fresh()), (330, '0'),
        (100, 'AcDbSymbolTableRecord'), (100, 'AcDbLayerTableRecord'),
        (2, LAYER), (70, '0'), (62, '7'), (6, 'Continuous'),
        (0, 'ENDTAB'),
        (0, 'TABLE'), (2, 'BLOCK_RECORD'), (5, fresh()), (330, '0'),
        (100, 'AcDbSymbolTable'), (70, '2'))
    block_handles = {}
    for name in ('*Model_Space', '*Paper_Space'):
        block_handles[name] = fresh()
        add((0, 'BLOCK_RECORD'), (5, block_handles[name]), (330, '0'),
            (100, 'AcDbSymbolTableRecord'), (100, 'AcDbBlockTableRecord'),
            (2, name))
    add((0, 'ENDTAB'), (0, 'ENDSEC'))
    add((0, 'SECTION'), (2, 'BLOCKS'))
    for name in ('*Model_Space', '*Paper_Space'):
        add((0, 'BLOCK'), (5, fresh()), (330, block_handles[name]),
            (100, 'AcDbEntity'), (8, LAYER), (100, 'AcDbBlockBegin'),
            (2, name), (70, '0'))
        point(10, (0., 0., 0.))
        add((3, name), (1, ''),
            (0, 'ENDBLK'), (5, fresh()), (330, block_handles[name]),
            (100, 'AcDbEntity'), (8, LAYER), (100, 'AcDbBlockEnd'))
    add((0, 'ENDSEC'))
    model = block_handles['*Model_Space']
    add((0, 'SECTION'), (2, 'ENTITIES'))
    for record in records:
        kind = record['type']
        add((0, kind), (5, fresh()), (330, model),
            (100, 'AcDbEntity'), (8, record['layer']))
        if record.get('linetype'):
            add((6, record['linetype']))
        if kind == 'LINE':
            add((100, 'AcDbLine'))
            point(10, record['start'])
            point(11, record['end'])
        elif kind == 'CIRCLE':
            add((100, 'AcDbCircle'))
            point(10, record['center'])
            add((40, _number(record['radius'])))
            point(210, (0., 0., 1.))
        elif kind == 'POINT':
            add((100, 'AcDbPoint'))
            point(10, record['point'])
        elif kind == 'LWPOLYLINE':
            add((100, 'AcDbPolyline'),
                (90, str(len(record['points']))),
                (70, '1' if record['closed'] else '0'),
                (43, '0.0'))
            for vertex in record['points']:
                add((10, _number(vertex[0])), (20, _number(vertex[1])))
        else:
            raise ValueError('未対応のDXF図形です。')
    add((0, 'ENDSEC'),
        (0, 'SECTION'), (2, 'OBJECTS'),
        (0, 'DICTIONARY'), (5, fresh()), (330, '0'),
        (100, 'AcDbDictionary'), (281, '1'),
        (0, 'ENDSEC'), (0, 'EOF'))
    pairs[seed_index] = (5, format(handle + 1, 'X'))
    return ''.join(f'{code}\n{value}\n'
                   for code, value in pairs).encode('ascii')


def read_records(payload):
    """Read back the ENTITIES section written by encode_records."""
    lines = payload.decode('ascii').splitlines()
    if len(lines) % 2:
        raise ValueError('DXFの行数が不正です。')
    pairs = [(int(lines[i]), lines[i + 1])
             for i in range(0, len(lines), 2)]
    records = []
    index = 0
    in_entities = False
    while index < len(pairs):
        code, value = pairs[index]
        if code == 2 and value == 'ENTITIES':
            in_entities = True
            index += 1
            continue
        if in_entities and code == 0 and value == 'ENDSEC':
            break
        if not in_entities or code != 0:
            index += 1
            continue
        kind = value
        index += 1
        fields = []
        while index < len(pairs) and pairs[index][0] != 0:
            fields.append(pairs[index])
            index += 1
        layer = next(v for c, v in fields if c == 8)

        def point(base):
            return [float(next(v for c, v in fields if c == base + off))
                    for off in (0, 10, 20)]

        if kind == 'LINE':
            record = dict(type=kind, layer=layer,
                          start=point(10), end=point(11))
            linetype = next((v for c, v in fields if c == 6), None)
            if linetype:
                record['linetype'] = linetype
            records.append(record)
        elif kind == 'CIRCLE':
            records.append(dict(
                type=kind, layer=layer, center=point(10),
                radius=float(next(v for c, v in fields if c == 40))))
        elif kind == 'POINT':
            records.append(dict(type=kind, layer=layer, point=point(10)))
        elif kind == 'LWPOLYLINE':
            xs = [float(v) for c, v in fields if c == 10]
            ys = [float(v) for c, v in fields if c == 20]
            flags = int(next(v for c, v in fields if c == 70))
            records.append(dict(
                type=kind, layer=layer, closed=bool(flags & 1),
                points=[[x, y, 0.] for x, y in zip(xs, ys)]))
        else:
            raise ValueError('未対応のDXF図形です。')
    return records


def encode_from_plan(plan, *, spar_diameter_mm, pipe_diameter_mm):
    """Master DXF payload for a plan, verified by read-back."""
    records = records_from_plan(
        plan, spar_diameter_mm=spar_diameter_mm,
        pipe_diameter_mm=pipe_diameter_mm)
    payload = encode_records(records)
    if read_records(payload) != records:
        raise ValueError('マスターDXFの読戻しで図形の定義が一致しません。')
    return payload
