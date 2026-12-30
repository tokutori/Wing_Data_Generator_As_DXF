"""JSON form of the settings previews' sketch layer.

The graphical settings editors keep user-created reference entities
(lines, circles, rectangles) and the constraint records over them and
over the built-in guides.  This module converts that state to and
from plain JSON-able dicts for settings.json, validating on the way
in so a hand-edited or corrupt section raises ValueError instead of
poisoning the canvases.  It is display-free so it can be unit tested
without Tk.
"""

import math

_KINDS = ('line', 'circle', 'rect')
_UNARY = ('fix', 'horizontal', 'vertical')
_PAIRS = ('parallel', 'perpendicular', 'coincident', 'concentric', 'equal')
_TYPES = _UNARY + _PAIRS


def _point(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError('スケッチの座標形式が不正です。')
    x, y = value
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool)
               and math.isfinite(v) for v in (x, y)):
        raise ValueError('スケッチの座標形式が不正です。')
    return (float(x), float(y))


def _entity_data(entity):
    if entity['kind'] == 'circle':
        return {'kind': 'circle',
                'center': [entity['center'][0], entity['center'][1]],
                'radius': entity['radius']}
    return {'kind': entity['kind'],
            'p1': [entity['p1'][0], entity['p1'][1]],
            'p2': [entity['p2'][0], entity['p2'][1]]}


def _ref_data(ref, index):
    kind, target, key = ref
    if kind == 'entity':
        return {'target': 'entity', 'index': index[id(target)], 'key': key}
    return {'target': 'builtin', 'name': target, 'key': key}


def serialize(entities, records, locked, equal_active):
    """Canvas state -> JSON-able dict (entity refs become indices)."""
    index = {id(entity): position
             for position, entity in enumerate(entities)}
    data_records = []
    for record in records:
        item = {'type': record['type'], 'a': _ref_data(record['a'], index)}
        if 'b' in record:
            item['b'] = _ref_data(record['b'], index)
        data_records.append(item)
    return {'version': 1,
            'entities': [_entity_data(entity) for entity in entities],
            'records': data_records,
            'locked': sorted(locked),
            'equal': bool(equal_active)}


def _parse_entity(item):
    if not isinstance(item, dict) or item.get('kind') not in _KINDS:
        raise ValueError('スケッチの図形形式が不正です。')
    if item['kind'] == 'circle':
        radius = item.get('radius')
        if not isinstance(radius, (int, float)) or isinstance(radius, bool) \
                or not math.isfinite(radius) or radius <= 0.:
            raise ValueError('スケッチの円の半径が不正です。')
        return {'kind': 'circle', 'center': _point(item.get('center')),
                'radius': float(radius)}
    return {'kind': item['kind'], 'p1': _point(item.get('p1')),
            'p2': _point(item.get('p2'))}


def _parse_ref(item, entities, line_keys, circle_keys):
    if not isinstance(item, dict):
        raise ValueError('スケッチの拘束対象の形式が不正です。')
    key = item.get('key')
    if key not in (None, 'p1', 'p2', 'center'):
        raise ValueError('スケッチの拘束対象の形式が不正です。')
    target = item.get('target')
    if target == 'entity':
        index = item.get('index')
        if not isinstance(index, int) or isinstance(index, bool) \
                or not 0 <= index < len(entities):
            raise ValueError('スケッチの拘束対象の形式が不正です。')
        entity = entities[index]
        if entity['kind'] == 'circle':
            if key not in (None, 'center'):
                raise ValueError('スケッチの拘束対象の形式が不正です。')
        elif key not in (None, 'p1', 'p2'):
            raise ValueError('スケッチの拘束対象の形式が不正です。')
        return ('entity', entity, key)
    if target == 'builtin':
        name = item.get('name')
        if name in line_keys:
            if key not in (None, 'p1', 'p2'):
                raise ValueError('スケッチの拘束対象の形式が不正です。')
        elif name in circle_keys:
            if key not in (None, 'center'):
                raise ValueError('スケッチの拘束対象の形式が不正です。')
        else:
            raise ValueError('スケッチの拘束対象の形式が不正です。')
        return ('builtin', name, key)
    raise ValueError('スケッチの拘束対象の形式が不正です。')


def deserialize(data, line_keys, circle_keys):
    """JSON-able dict -> (entities, records, locked, equal_active).

    ``line_keys`` / ``circle_keys`` are the canvas's built-in target
    names, used to validate built-in references."""
    if not isinstance(data, dict) or data.get('version') != 1:
        raise ValueError('スケッチの設定形式が不正です。')
    raw_entities = data.get('entities')
    raw_records = data.get('records')
    raw_locked = data.get('locked')
    if not isinstance(raw_entities, list) or not isinstance(raw_records, list) \
            or not isinstance(raw_locked, list) \
            or not all(isinstance(name, str) for name in raw_locked):
        raise ValueError('スケッチの設定形式が不正です。')
    entities = [_parse_entity(item) for item in raw_entities]
    records = []
    for item in raw_records:
        if not isinstance(item, dict) or item.get('type') not in _TYPES:
            raise ValueError('スケッチの拘束形式が不正です。')
        record = {'type': item['type'],
                  'a': _parse_ref(item.get('a'), entities,
                                  line_keys, circle_keys)}
        if item['type'] in _PAIRS:
            if 'b' not in item:
                raise ValueError('スケッチの拘束形式が不正です。')
            record['b'] = _parse_ref(item['b'], entities,
                                     line_keys, circle_keys)
        records.append(record)
    return entities, records, set(raw_locked), bool(data.get('equal', False))
