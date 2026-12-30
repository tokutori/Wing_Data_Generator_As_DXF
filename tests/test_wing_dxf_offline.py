"""Offline layout and deterministic export checks on the synthetic sample."""

import copy
import json
from pathlib import Path
import tempfile
import unittest

from wing_dxf.export import export_wings
from wing_dxf.geometry import read_wing

from tests.example_settings import dummy_label
from tests.example_settings import example_balsa, example_design, example_kwargs, example_nesting


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / 'wing_dxf/examples'
SAMPLE = EXAMPLES / 'sample-rib-07.json'


def load(path):
    return json.loads(path.read_bytes())


class WingDxfOfflineTests(unittest.TestCase):
    def test_deterministic_bundle_retains_previous_exports(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'result'
            first, wings, errors = export_wings([SAMPLE], destination,
                                         balsa_settings=example_balsa())
            second, _, _ = export_wings([SAMPLE], destination,
                                         balsa_settings=example_balsa())
            self.assertEqual(first, destination)
            self.assertNotEqual(first, second)
            self.assertFalse(errors)
            self.assertEqual(len(wings[0]['outputs']), 3)
            self.assertEqual((first / 'manifest.json').read_bytes(),
                             (second / 'manifest.json').read_bytes())
            for output in wings[0]['outputs']:
                self.assertEqual((first / output['path']).read_bytes(),
                                 (second / output['path']).read_bytes())

    def test_invalid_wing_is_reported_without_withholding_valid_wings(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            wrong = root / 'broken.json'
            data = load(SAMPLE)
            data['inner_outline']['segments'][0]['end'][0] += .01
            wrong.write_text(json.dumps(data))
            out, wings, errors = export_wings([wrong, SAMPLE], root / 'result',
                             balsa_settings=example_balsa())
            self.assertEqual(len(wings), 1)
            self.assertEqual(len(errors), 1)
            self.assertIn('連続', errors[0]['message'])
            # Shared manifest: code/input number/fixed message
            # only; the detailed error stays local.
            shared = load(out / 'manifest.json')['errors']
            self.assertEqual(len(shared), 1)
            self.assertEqual(shared[0]['input_index'], 1)
            self.assertNotIn('input', shared[0])
            self.assertNotIn('broken.json', str(shared))

    def test_rejects_unmeasured_text_or_bad_triangle_height(self):
        catalog = {'7': dummy_label(7)}
        data = load(SAMPLE)
        data['simplex'] = dict(catalog['7'], strokes=[])
        with self.assertRaisesRegex(ValueError, '実測線'):
            read_wing(data)
        # A triangle label at its own height is accepted, but the height
        # must be a positive finite number.
        data = load(SAMPLE)
        data['triangle_simplex'] = dict(copy.deepcopy(catalog['7']),
                                        height_mm=8)
        self.assertTrue(read_wing(data).triangle_strokes)
        data['triangle_simplex'] = dict(copy.deepcopy(catalog['7']),
                                        height_mm=0)
        with self.assertRaisesRegex(ValueError, 'height_mm'):
            read_wing(data)


if __name__ == '__main__':
    unittest.main()
