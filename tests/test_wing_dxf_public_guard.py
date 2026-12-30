"""Public-tree guards for local aircraft data and bundled examples."""

from pathlib import Path
import unittest

from wing_dxf.build_app import EXAMPLES, _example_destination


ROOT = Path(__file__).resolve().parents[1]


class PublicGuardTests(unittest.TestCase):
    def test_local_aircraft_data_and_generated_geometry_are_ignored(self):
        patterns = {
            line.strip()
            for line in (ROOT / '.gitignore').read_text(
                encoding='utf-8').splitlines()
            if line.strip() and not line.lstrip().startswith('#')
        }
        self.assertTrue({
            'local/', '*.local.json', 'settings.json', '*.dxf',
            'manifest.json',
        }.issubset(patterns))

    def test_private_catalog_is_not_packaged(self):
        self.assertFalse(any('catalog' in name for name in EXAMPLES))
        self.assertFalse(list((ROOT / 'wing_dxf' / 'examples').rglob('*catalog*.json')))

    def test_frozen_entry_point_has_no_relative_imports(self):
        # PyInstaller runs gui.py as a top-level script, so a relative
        # import there fails in the frozen app although -m works.
        source = (ROOT / 'wing_dxf' / 'gui.py').read_text(encoding='utf-8')
        self.assertNotRegex(source, r'(?m)^from \.+')

    def test_bundled_example_destinations_preserve_subdirectories(self):
        destinations = {
            _example_destination(example) / Path(example).name
            for example in EXAMPLES
        }
        self.assertEqual(len(destinations), len(EXAMPLES))
        self.assertIn(
            Path('wing_dxf/examples/team_b/ribs.csv'), destinations)
        self.assertIn(
            Path('wing_dxf/examples/team_b/naca3418.dat'), destinations)


if __name__ == '__main__':
    unittest.main()


class ExampleJsonTests(unittest.TestCase):
    def test_example_json_alone_generates_all_parts_and_nesting(self):
        import tempfile
        from wing_dxf.export import export_wings
        with tempfile.TemporaryDirectory() as directory:
            dest, wings, errors = export_wings(
                [ROOT / 'wing_dxf' / 'examples' / 'example.json'],
                Path(directory))
            self.assertEqual(errors, [])
            names = {path.name for path in Path(dest).rglob('*.dxf')}
        self.assertTrue(any('補強用バルサ' in n and '板取り' not in n
                            for n in names))
        self.assertTrue(any('三角バルサ' in n and '板取り' not in n
                            for n in names))
        self.assertTrue(any('CNC' in n for n in names))
        self.assertEqual(
            sum('板取り' in n for n in names), 2)
