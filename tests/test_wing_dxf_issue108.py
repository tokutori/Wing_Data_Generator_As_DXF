"""Issue #108: balsa holes red, label strokes yellow."""

from pathlib import Path
import shutil
import tempfile
import unittest

from wing_dxf.export import export_wings, read_entities
from wing_dxf.nesting import NestingSettings

from tests.example_settings import dummy_settings
from tests.example_settings import (
    example_balsa, example_design, example_kwargs, example_nesting)

EXAMPLES = Path(__file__).resolve().parents[1] / 'wing_dxf' / 'examples'


class Issue108Tests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        destination, wings, errors = export_wings(
            [EXAMPLES / 'sample-rib-07.json'], Path(folder) / 'out',
            balsa_settings=dummy_settings(folder, 7),
                nesting_settings=example_nesting())
        self.assertEqual(errors, [])
        self.destination = destination
        self.dxf = sorted(str(p.relative_to(destination))
                          for p in destination.rglob('*.dxf'))

    def records(self, fragment, nesting=False):
        matches = [p for p in self.dxf if fragment in p
                   and ('板取り' in p) == nesting]
        self.assertEqual(len(matches), 1, matches)
        return read_entities((self.destination / matches[0]).read_bytes())

    def assert_balsa_coloured(self, records):
        holes = [r for r in records if r['type'] == 'CIRCLE']
        self.assertTrue(holes)
        for hole in holes:
            self.assertEqual(hole['layer'], 'OUTLINE')
            self.assertEqual(hole.get('color'), example_balsa().hole_color_aci)
        text = [r for r in records if r['layer'] == 'TEXT']
        self.assertTrue(text)
        for stroke in text:
            self.assertEqual(stroke.get('color'), example_balsa().label_color_aci)

    def test_individual_balsa_holes_are_red(self):
        self.assert_balsa_coloured(self.records('補強用バルサ'))
        self.assert_balsa_coloured(self.records('三角バルサ'))

    def test_nesting_balsa_holes_are_red(self):
        self.assert_balsa_coloured(
            self.records('補強用バルサ', nesting=True))
        self.assert_balsa_coloured(
            self.records('三角バルサ', nesting=True))

    def test_cnc_holes_have_no_colour(self):
        records = self.records('CNC')
        holes = [r for r in records if r['type'] == 'CIRCLE']
        self.assertTrue(holes)
        for record in records:
            self.assertNotIn('color', record)


if __name__ == '__main__':
    unittest.main()
