import unittest

from wing_dxf import sketch_store


LINE_KEYS = ('chord', 'stringer', 'trailing')
CIRCLE_KEYS = ('spar',)


def sample_state():
    line = {'kind': 'line', 'p1': (1., 2.), 'p2': (30., 5.)}
    circle = {'kind': 'circle', 'center': (50., 0.), 'radius': 5.}
    entities = [line, circle]
    records = [
        {'type': 'horizontal', 'a': ('entity', line, None)},
        {'type': 'fix', 'a': ('entity', circle, None)},
        {'type': 'coincident', 'a': ('builtin', 'spar', 'center'),
         'b': ('entity', line, 'p2')},
        {'type': 'parallel', 'a': ('builtin', 'chord', None),
         'b': ('entity', line, None)},
    ]
    return entities, records


class SketchStoreTest(unittest.TestCase):

    def test_round_trip(self):
        entities, records = sample_state()
        data = sketch_store.serialize(entities, records,
                                      {'spar_diameter_mm'}, True)
        self.assertEqual(data['version'], 1)
        self.assertEqual(data['locked'], ['spar_diameter_mm'])
        self.assertTrue(data['equal'])
        out_entities, out_records, locked, equal = sketch_store.deserialize(
            data, LINE_KEYS, CIRCLE_KEYS)
        self.assertEqual(len(out_entities), 2)
        self.assertEqual(out_entities[0]['p2'], (30., 5.))
        self.assertEqual(out_entities[1]['radius'], 5.)
        self.assertEqual(locked, {'spar_diameter_mm'})
        self.assertTrue(equal)
        # Entity references point at the rebuilt entity objects.
        self.assertIs(out_records[0]['a'][1], out_entities[0])
        self.assertIs(out_records[2]['b'][1], out_entities[0])
        self.assertEqual(out_records[2]['a'], ('builtin', 'spar', 'center'))
        self.assertEqual(out_records[3]['a'], ('builtin', 'chord', None))

    def test_serialized_form_is_json_plain(self):
        import json
        entities, records = sample_state()
        data = sketch_store.serialize(entities, records, set(), False)
        json.dumps(data)  # must not raise

    def test_rejects_bad_version(self):
        with self.assertRaises(ValueError):
            sketch_store.deserialize({'version': 2, 'entities': [],
                                      'records': [], 'locked': []},
                                     LINE_KEYS, CIRCLE_KEYS)

    def test_rejects_bad_entity(self):
        data = {'version': 1, 'records': [], 'locked': [],
                'entities': [{'kind': 'spline', 'p1': [0, 0], 'p2': [1, 1]}]}
        with self.assertRaises(ValueError):
            sketch_store.deserialize(data, LINE_KEYS, CIRCLE_KEYS)

    def test_rejects_nan_and_bad_radius(self):
        data = {'version': 1, 'records': [], 'locked': [],
                'entities': [{'kind': 'circle', 'center': [0, 0],
                              'radius': float('nan')}]}
        with self.assertRaises(ValueError):
            sketch_store.deserialize(data, LINE_KEYS, CIRCLE_KEYS)
        data['entities'][0]['radius'] = -1.
        with self.assertRaises(ValueError):
            sketch_store.deserialize(data, LINE_KEYS, CIRCLE_KEYS)

    def test_rejects_unknown_builtin_and_bad_index(self):
        entities, _records = sample_state()
        data = sketch_store.serialize(entities, [], set(), False)
        data['records'] = [{'type': 'horizontal',
                            'a': {'target': 'builtin', 'name': 'nope',
                                  'key': None}}]
        with self.assertRaises(ValueError):
            sketch_store.deserialize(data, LINE_KEYS, CIRCLE_KEYS)
        data['records'] = [{'type': 'fix',
                            'a': {'target': 'entity', 'index': 9,
                                  'key': None}}]
        with self.assertRaises(ValueError):
            sketch_store.deserialize(data, LINE_KEYS, CIRCLE_KEYS)

    def test_rejects_pair_without_b(self):
        data = {'version': 1, 'entities': [], 'locked': [],
                'records': [{'type': 'parallel',
                             'a': {'target': 'builtin', 'name': 'chord',
                                   'key': None}}]}
        with self.assertRaises(ValueError):
            sketch_store.deserialize(data, LINE_KEYS, CIRCLE_KEYS)

    def test_settings_round_trip_with_sketch(self):
        import tempfile
        from pathlib import Path
        from wing_dxf.settings import Settings, load_settings, save_settings
        entities, records = sample_state()
        sketch = {'dat': sketch_store.serialize(entities, records,
                                                 set(), False)}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'settings.json'
            save_settings(path, Settings(sketch=sketch))
            loaded = load_settings(path)
        self.assertEqual(loaded.sketch, sketch)

    def test_settings_without_sketch_stays_absent(self):
        import tempfile
        from pathlib import Path
        from wing_dxf.settings import Settings, load_settings, save_settings
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'settings.json'
            save_settings(path, Settings())
            self.assertNotIn('sketch', path.read_text(encoding='utf-8'))
            self.assertEqual(load_settings(path).sketch, {})


if __name__ == '__main__':
    unittest.main()
