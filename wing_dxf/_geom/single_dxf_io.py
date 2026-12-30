"""Exact, millimetre DXF encoding of plain entity records.

LINE, CIRCLE and SPLINE group codes follow Autodesk's DXF reference;
text is the actual SHX stroke geometry, not a TEXT entity whose
appearance depends on a receiver's font installation.  Unsupported
records are rejected, never sampled or simplified.  Only the encoder
the DXF planner uses is kept here.

Official geometry references:
https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-DXF/files/GUID-FCEF5726-53AE-4C43-B4EA-C84EB8686A66.htm
https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-DXF/files/GUID-8663262B-222C-414D-B133-4A8506A27C18.htm
https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-DXF/files/GUID-E1F884F8-AA90-4864-A215-3182D47A9C74.htm
https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-DXF/files/GUID-D94802B0-8BE8-4AC9-8054-17197688AFDB.htm
"""

import importlib.util
import math
from pathlib import Path


_STRUCTURE = None


def _structure():
    global _STRUCTURE
    if _STRUCTURE is None:
        spec=importlib.util.spec_from_file_location('_wing_single_dxf_structure',Path(__file__).with_name('single_dxf_structure.py'))
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        if max(int(value,16) for value in module.metadata_handles())>=module.FIRST_ENTITY_HANDLE:
            raise ValueError('DXFの標準構造と図形のハンドルが重複します。')
        _STRUCTURE=module
    return _STRUCTURE



def _finite(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError('DXFの座標・半径・ノット・重みが有限の数ではありません。')
    return float(value)



def _number(value):
    return format(_finite(value) + 0., '.17g')


def _dxf(records):
    """Write exact entities in the R2010 (AC1024) structure."""
    structure = _structure()
    pairs = []
    handle = structure.FIRST_ENTITY_HANDLE-1

    def fresh():
        nonlocal handle
        handle += 1
        return format(handle, 'X')

    def add(*items):
        pairs.extend(items)

    def point(code, values):
        for offset, value in zip((0, 10, 20), values):
            add((code + offset, _number(value)))

    add((0, 'SECTION'), (2, 'HEADER'), (9, '$ACADVER'), (1, 'AC1024'),
        (9, '$INSUNITS'), (70, '4'), (9, '$MEASUREMENT'), (70, '1'),
        (9, '$DWGCODEPAGE'), (3, 'ANSI_1252'), (9, '$HANDSEED'))
    seed_index=len(pairs)
    add((5, '0'), (0, 'ENDSEC'))
    for name in ('TABLES','BLOCKS'):
        add((0,'SECTION'),(2,name))
        pairs.extend(getattr(structure,name))
        add((0,'ENDSEC'))
    model=structure.MODEL_SPACE_HANDLE
    add((0, 'SECTION'), (2, 'ENTITIES'))
    for record in records:
        kind = record['type']
        add((0, kind), (5, fresh()), (330, model), (100, 'AcDbEntity'),
            (8, record['layer']))
        if kind == 'LINE':
            add((100, 'AcDbLine'))
            point(10, record['start'])
            point(11, record['end'])
        elif kind == 'CIRCLE':
            add((100, 'AcDbCircle'))
            point(10, record['center'])
            add((40, _number(record['radius'])))
            point(210, (0., 0., 1.))
        elif kind == 'SPLINE':
            add((100, 'AcDbSpline'))
            point(210, (0., 0., 1.))
            flags = (8 | int(record['closed']) | (2 if record['periodic'] else 0)
                     | (4 if record['rational'] else 0))
            add((70, str(flags)), (71, str(record['degree'])),
                (72, str(len(record['knots']))), (73, str(len(record['points']))),
                (74, '0'))
            add(*[(40, _number(value)) for value in record['knots']])
            add(*[(41, _number(value)) for value in record['weights']])
            for value in record['points']:
                point(10, value)
        else:
            raise ValueError('未対応のDXF図形です。')
    add((0, 'ENDSEC'), (0, 'SECTION'), (2, 'OBJECTS'))
    pairs.extend(structure.OBJECTS)
    add((0, 'ENDSEC'), (0, 'EOF'))
    pairs[seed_index]=(5,format(handle+1,'X'))
    return ''.join(f'{code}\n{value}\n' for code, value in pairs).encode('ascii')


