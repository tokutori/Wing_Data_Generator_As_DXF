import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wing_dxf.export import export_wings, read_entities
from wing_dxf.geometry import Part
from wing_dxf.nesting import NestingSettings, pack_parts
from wing_dxf.settings import load_settings, save_settings, Settings

from tests.example_settings import (
    example_balsa, example_design, example_kwargs, example_nesting)

EXAMPLE = (Path(__file__).resolve().parents[1]
           / 'wing_dxf' / 'examples' / 'sample-rib-07.json')


def rectangle(width, height):
    return Part(kind='balsa', thickness_mm=3.0, holes=[], outline=[
        [0.0, 0.0, 0.0], [width, 0.0, 0.0],
        [width, height, 0.0], [0.0, height, 0.0]])


class NestingSettingsTests(unittest.TestCase):
    def test_example_board_values(self):
        settings = example_nesting()
        self.assertTrue(settings.emit)
        self.assertEqual(settings.board_width_mm, 130)
        self.assertEqual(settings.board_length_mm, 760)
        self.assertEqual(settings.gap_mm, 7)

    def test_dict_round_trip_and_validation(self):
        settings = NestingSettings(emit=True, board_width_mm=130,
                                   board_length_mm=760, gap_mm=2.5,
                                   triangle_quantity=3)
        self.assertEqual(NestingSettings.from_dict(settings.to_dict()), settings)
        self.assertEqual(NestingSettings.from_dict(None), NestingSettings())
        with self.assertRaises(ValueError):
            NestingSettings(board_width_mm=0)
        with self.assertRaises(ValueError):
            NestingSettings(gap_mm=-1)
        with self.assertRaises(ValueError):
            NestingSettings(gap_mm=1.0)
        self.assertEqual(NestingSettings(gap_mm=1.5).gap_mm, 1.5)
        with self.assertRaises(ValueError):
            NestingSettings.from_dict({'unknown': 1})

    def test_example_triangle_quantity_is_three(self):
        self.assertEqual(example_nesting().triangle_quantity, 3)
        with self.assertRaises(ValueError):
            NestingSettings(triangle_quantity=0)
        with self.assertRaises(ValueError):
            NestingSettings(triangle_quantity=1.5)

    def test_settings_file_round_trip_keeps_nesting(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'settings.json'
            wanted = Settings(nesting=NestingSettings(emit=True, gap_mm=7))
            save_settings(path, wanted)
            self.assertEqual(load_settings(path), wanted)
            save_settings(path, Settings())
            self.assertEqual(load_settings(path), Settings())


class PackPartsTests(unittest.TestCase):
    def test_strips_spill_to_a_second_sheet_with_the_gap(self):
        items = [(f'rib {index}', rectangle(4.0, 19.1)) for index in range(8)]
        sheets, info = pack_parts(items, example_nesting())
        self.assertEqual(len(sheets), 2)
        self.assertEqual([len(sheet) for sheet in sheets], [6, 2])
        self.assertEqual(info['sheets'], 2)
        self.assertEqual(len(info['parts']), 8)

    def test_wide_part_is_rotated_to_fit(self):
        sheets, _ = pack_parts([('wide', rectangle(14.0, 2.5))],
                               example_nesting())
        self.assertEqual(len(sheets), 1)
        placed = sheets[0][0][1]
        xs = [point[0] for point in placed.outline]
        ys = [point[1] for point in placed.outline]
        self.assertAlmostEqual(max(xs) - min(xs), 2.5)
        self.assertAlmostEqual(max(ys) - min(ys), 14.0)

    def test_part_that_fits_nowhere_is_an_error(self):
        with self.assertRaises(ValueError):
            pack_parts([('huge', rectangle(14.0, 77.0))],
                       example_nesting())

    def test_tapered_parts_interlock_in_alternating_columns(self):
        def trapezoid():
            return Part(kind='triangle', thickness_mm=3.0, holes=[], outline=[
                [0.0, 0.0, 0.0], [2.5, 0.0, 0.0],
                [1.5, 11.0, 0.0], [1.0, 11.0, 0.0]])
        items = [(f'rib {index}', trapezoid()) for index in range(6)]
        sheets, _ = pack_parts(items, example_nesting())
        self.assertEqual(len(sheets), 1)
        right = max(point[0] for _, part in sheets[0] for point in part.outline)
        # Interlocking the flipped column against the first keeps the
        # occupied width within the measured bound.
        self.assertLessEqual(right, 9.2)

    def test_eight_kites_fit_on_one_sheet_with_the_flipped_phase(self):
        # The triangle outline of the bundled synthetic sample rib,
        # translated to the origin.  The outline is chiral, so the
        # alternating flipped columns mesh closer than bounding boxes.
        outline = [[4.917299, 4.696826], [5.561954, 4.546568],
                   [6.377147, 4.351514], [7.164638, 4.158476],
                   [7.923236, 3.96804], [8.651858, 3.781064],
                   [9.349473, 3.598192], [9.775135, 3.484368],
                   [9.707759, 3.254019], [15.721344, 1.745112],
                   [9.53931, 1.273457], [9.566817, 1.035038],
                   [9.15425, 0.988922], [8.443314, 0.909922],
                   [7.702326, 0.828014], [6.932419, 0.743363],
                   [6.134888, 0.65614], [5.311027, 0.566513],
                   [4.462239, 0.474651], [3.589819, 0.380723],
                   [2.695222, 0.285006], [1.779798, 0.187562],
                   [0.84511, 0.088775], [0.0, 0.0]]
        def kite():
            return Part(kind='triangle', thickness_mm=3.0, holes=[],
                        outline=[[x, y, 0.0] for x, y in outline])
        items = [(f'kite {index}', kite()) for index in range(8)]
        sheets, _ = pack_parts(items, example_nesting())
        self.assertEqual(len(sheets), 1)
        self.assertEqual(len(sheets[0]), 8)

    def test_gap_is_kept_between_neighbours(self):
        items = [(f'rib {index}', rectangle(2.5, 14.0)) for index in range(8)]
        sheets, _ = pack_parts(items, example_nesting())
        self.assertEqual(len(sheets), 1)
        boxes = []
        for _, part in sheets[0]:
            xs = [point[0] for point in part.outline]
            ys = [point[1] for point in part.outline]
            boxes.append((min(xs), min(ys), max(xs), max(ys)))
        for index, a in enumerate(boxes):
            for b in boxes[index + 1:]:
                separated = (a[2] + 0.7 - 1e-7 <= b[0] or b[2] + 0.7 - 1e-7 <= a[0]
                             or a[3] + 0.7 - 1e-7 <= b[1] or b[3] + 0.7 - 1e-7 <= a[1])
                self.assertTrue(separated)


class ExportNestingTests(unittest.TestCase):
    def test_enabled_export_writes_sheet_dxfs(self):
        with tempfile.TemporaryDirectory() as folder:
            destination, wings, errors = export_wings(
                [EXAMPLE], Path(folder) / 'out',
                balsa_settings=example_balsa(),
                nesting_settings=example_nesting())
            self.assertEqual(errors, [])
            nesting_dir = destination / '板取り'
            files = sorted(path.name for path in nesting_dir.glob('*.dxf'))
            self.assertEqual(files, ['デモ番翼-三角バルサ-板取り.dxf',
                                     'デモ番翼-補強用バルサ-板取り.dxf'])
            manifest = json.loads((destination / 'manifest.json').read_text())
            self.assertEqual(len(manifest['nesting']), 2)
            by_kind = {entry['kind']: entry for entry in manifest['nesting']}
            # The example master is one rib; the default quantity is three.
            self.assertEqual(len(by_kind['triangle']['parts']), 3)
            self.assertEqual(len(by_kind['balsa']['parts']), 1)
            for entry in manifest['nesting']:
                self.assertEqual(entry['sheets'], 1)
                payload = (destination / entry['path']).read_bytes()
                records = read_entities(payload)
                self.assertTrue(any(record['layer'] == 'SHEET' for record in records))
                self.assertTrue(any(record['layer'] == 'OUTLINE' for record in records))

    def test_disabled_export_has_no_nesting_output(self):
        with tempfile.TemporaryDirectory() as folder:
            destination, wings, errors = export_wings(
                [EXAMPLE], Path(folder) / 'out',
                balsa_settings=example_balsa(),
                nesting_settings=example_nesting(emit=False))
            self.assertEqual(errors, [])
            self.assertFalse((destination / '板取り').exists())
            manifest = json.loads((destination / 'manifest.json').read_text())
            self.assertNotIn('nesting', manifest)


if __name__ == '__main__':
    unittest.main()
