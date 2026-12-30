"""dat parsing, master generation, parameter CSV, and dat export checks."""

import json
import math
from pathlib import Path
import tempfile
import unittest

from wing_dxf.dat_master import (DatMasterSettings, build_master, is_parameter_csv,
                                 parse_dat, read_parameter_csv)
from wing_dxf.export import export_wings
from wing_dxf.geometry import plan_parts, read_wing
from wing_dxf.settings import Settings, load_settings, save_settings

from tests.example_settings import example_balsa, example_design, example_kwargs


def naca_0012_rows(per_surface=60):
    """Selig-order (x, y) rows of a NACA 0012 with a closed trailing edge."""
    def half_thickness(x):
        return 5 * 0.12 * (0.2969 * math.sqrt(x) - 0.1260 * x - 0.3516 * x ** 2
                           + 0.2843 * x ** 3 - 0.1036 * x ** 4)
    xs = [0.5 * (1 - math.cos(math.pi * i / per_surface)) for i in range(per_surface + 1)]
    upper = [(x, half_thickness(x)) for x in xs]
    lower = [(x, -half_thickness(x)) for x in xs]
    return list(reversed(upper)) + lower[1:]


def dat_text(rows, name='NACA 0012'):
    return '\n'.join([name] + [f'{x:.6f} {y:.6f}' for x, y in rows]) + '\n'


def distance_to_outline(point, segments):
    def segment_distance(p, a, b):
        edge = (b[0] - a[0], b[1] - a[1])
        length2 = edge[0] ** 2 + edge[1] ** 2
        t = 0. if length2 == 0. else max(0., min(1., (
            (p[0] - a[0]) * edge[0] + (p[1] - a[1]) * edge[1]) / length2))
        return math.dist(p, (a[0] + t * edge[0], a[1] + t * edge[1]))
    return min(segment_distance(point, tuple(s['start'][:2]), tuple(s['end'][:2]))
               for s in segments)


class ParseDatTests(unittest.TestCase):
    def test_normalizes_scale_offset_and_closing_point(self):
        rows = naca_0012_rows()
        base = parse_dat(dat_text(rows))
        moved = [(x * 2.54 + 0.25, y * 2.54) for x, y in rows]
        moved.append(moved[0])
        reparsed = parse_dat(dat_text(moved))
        self.assertEqual(len(base), len(reparsed))
        for expected, actual in zip(base, reparsed):
            self.assertAlmostEqual(expected[0], actual[0], places=5)
            self.assertAlmostEqual(expected[1], actual[1], places=5)
        self.assertAlmostEqual(min(x for x, _ in base), 0.)
        self.assertAlmostEqual(max(x for x, _ in base), 1.)

    def test_rejects_short_broken_and_two_section_files(self):
        with self.assertRaises(ValueError):
            parse_dat('X\n0 0\n1 0\n')
        rows = naca_0012_rows()
        broken = dat_text(rows).replace('0.500000', 'abc', 1)
        with self.assertRaises(ValueError):
            parse_dat(broken)
        with self.assertRaises(ValueError):
            parse_dat('X\n61 61\n' + dat_text(rows, name=''))


class BuildMasterTests(unittest.TestCase):
    def setUp(self):
        self.points = parse_dat(dat_text(naca_0012_rows()))
        self.master = build_master('デモ番翼-7リブ', self.points, 760.,
                                   settings=example_design(),
                                   dat_name='naca0012.dat')

    def test_chord_and_horizontal_guides(self):
        guides = self.master['guides']
        self.assertEqual(guides['chord']['start'], guides['horizontal']['start'])
        self.assertAlmostEqual(guides['chord']['start'][0], 0., places=6)
        self.assertAlmostEqual(guides['chord']['end'][0], 76., places=6)
        self.assertNotEqual(guides['chord']['end'], guides['horizontal']['end'])

    def test_spar_hole_is_the_perpendicular_midpoint(self):
        hole, = self.master['original_holes']
        self.assertEqual(self.master['spar_hole_index'], 0)
        self.assertAlmostEqual(hole['radius_cm'], 1.9)
        self.assertAlmostEqual(hole['center'][0], 31.92, delta=0.6)
        # NACA 0012 half thickness at 42% is about 4.3 cm at a 76 cm chord.
        self.assertAlmostEqual(hole['center'][1], 2.17, delta=0.2)

    def test_stringer_endpoints_lie_on_the_outline_at_the_station(self):
        segments = self.master['inner_outline']['segments']
        guide = self.master['guides']['stringer']
        for endpoint in (guide['start'], guide['end']):
            self.assertAlmostEqual(
                distance_to_outline(tuple(endpoint[:2]), segments), 0., places=6)
            self.assertAlmostEqual(endpoint[0], 34.2, delta=1.0)

    def test_trailing_endpoints_are_vertices_62_mm_from_the_apex(self):
        segments = self.master['inner_outline']['segments']
        vertices = {tuple(s['start']) for s in segments}
        apex = tuple(self.master['guides']['chord']['end'])
        guide = self.master['guides']['trailing']
        for endpoint in (guide['start'], guide['end']):
            self.assertIn(tuple(endpoint), vertices)
            self.assertAlmostEqual(math.dist(tuple(endpoint), apex), 6.2, delta=0.35)

    def test_trailing_step_scales_with_the_offset_base(self):
        # Issue #83: the step is the offset base, here 2 mm.
        master = build_master('デモ番翼-7リブ', self.points, 760.,
                              settings=example_design(offset_base_mm=2.),
                              dat_name='naca0012.dat')
        segments = master['inner_outline']['segments']
        starts = [tuple(s['start'][:2]) for s in segments]
        apex = tuple(master['guides']['chord']['end'][:2])
        guide = master['guides']['trailing']
        for key in ('start', 'end'):
            endpoint = tuple(guide[key][:2])
            index = starts.index(endpoint)
            neighbours = (starts[(index - 1) % len(starts)],
                          starts[(index + 1) % len(starts)])
            surface = (neighbours[0] if neighbours[1] == apex
                       else neighbours[1])
            self.assertAlmostEqual(math.dist(endpoint, apex), 6.2, places=6)
            self.assertAlmostEqual(math.dist(surface, endpoint), 0.2,
                                   places=6)
            self.assertAlmostEqual(math.dist(surface, apex),
                                   math.sqrt(6.2 ** 2 - 0.2 ** 2), places=6)

    def test_generated_master_plans_all_three_parts(self):
        parts = {part.kind for part in plan_parts(read_wing(self.master, example_balsa()))}
        self.assertEqual(parts, {'balsa', 'triangle', 'cnc'})

    def test_settings_validation(self):
        with self.assertRaises(ValueError):
            DatMasterSettings(spar_position_pct=100.)
        with self.assertRaises(ValueError):
            DatMasterSettings(spar_diameter_mm=0.)
        with self.assertRaises(ValueError):
            DatMasterSettings(trailing_distance_mm=-1.)
        with self.assertRaises(ValueError):
            build_master('デモ番翼-7リブ', self.points, 760.,
                         settings=example_design(),
                         overrides=dict(trailing_distance_mm=2000.))


class ParameterCsvTests(unittest.TestCase):
    def test_rows_overrides_and_per_row_errors(self):
        raw = ('rib,dat,chord_mm,spar_diameter_mm\n'
               'デモ番翼-7リブ,a.dat,1000,\n'
               'サンプル番翼-14リブ,b.dat,abc,20\n'
               'サンプル番翼-15リブ,c.dat,800,20\n').encode('utf-8')
        entries = read_parameter_csv(raw)
        self.assertEqual([entry[0] for entry in entries],
                         ['デモ番翼-7リブ', 'サンプル番翼-14リブ', 'サンプル番翼-15リブ'])
        self.assertIsNone(entries[0][2])
        self.assertIsNone(entries[0][1]['spar_diameter_mm'])
        self.assertIsNotNone(entries[1][2])
        self.assertIsNone(entries[1][1])
        self.assertEqual(entries[2][1]['spar_diameter_mm'], 20.)

    def test_file_level_format_errors_raise(self):
        with self.assertRaises(ValueError):
            read_parameter_csv('rib,dat\nデモ番翼-7リブ,a.dat\n'.encode('utf-8'))
        with self.assertRaises(ValueError):
            read_parameter_csv(
                'rib,dat,chord_mm,unknown\nデモ番翼-7リブ,a.dat,1000,1\n'.encode('utf-8'))

    def test_duplicate_rib_and_absolute_dat_are_row_errors(self):
        raw = ('rib,dat,chord_mm\n'
               'デモ番翼-7リブ,a.dat,1000\n'
               'デモ番翼-7リブ,a.dat,1000\n'
               'サンプル番翼-14リブ,/abs/a.dat,1000\n').encode('utf-8')
        entries = read_parameter_csv(raw)
        self.assertIsNone(entries[0][2])
        self.assertIsNotNone(entries[1][2])
        self.assertIsNotNone(entries[2][2])

    def test_header_sniffing(self):
        self.assertTrue(is_parameter_csv(b'rib,dat,chord_mm\n'))
        self.assertFalse(is_parameter_csv(b'rib,element,x_cm,y_cm\n'))
        self.assertFalse(is_parameter_csv(b'not a csv'))


class DatExportTests(unittest.TestCase):
    def test_export_writes_dxfs_and_the_generated_master(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'naca0012.dat').write_text(dat_text(naca_0012_rows()), encoding='utf-8')
            csv_path = root / 'ribs.csv'
            csv_path.write_text(
                'rib,dat,chord_mm\n'
                'デモ番翼-7リブ,naca0012.dat,1000\n'
                'サンプル番翼-14リブ,missing.dat,900\n', encoding='utf-8')
            folder, wings, errors = export_wings(
                [csv_path], root / '出力',
                **example_kwargs(nesting_settings=None))
            self.assertIsNotNone(folder)
            self.assertEqual(len(wings), 1)
            self.assertEqual(len(errors), 1)
            self.assertEqual(errors[0]['rib'], 'サンプル番翼-14リブ')
            # Three part DXFs plus the generated master's own DXF
            # (Issue #80).
            self.assertEqual(len(sorted(folder.rglob('*.dxf'))), 4)
            record = json.loads((folder / 'manifest.json').read_bytes())['wings'][0]
            master_dxf = folder / record['master_dxf']['path']
            self.assertTrue(master_dxf.is_file())
            self.assertEqual(master_dxf.parent.name, 'マスターDXF')
            generated = folder / record['generated_master']['path']
            self.assertTrue(generated.is_file())
            self.assertEqual(generated.parent.name, '生成マスター')
            # The generated master is a reusable JSON master input.
            again, again_wings, again_errors = export_wings(
                [generated], root / '再出力',
                **example_kwargs(nesting_settings=None))
            self.assertEqual((len(again_wings), again_errors), (1, []))
            self.assertIsNotNone(again)


class DatSettingsTests(unittest.TestCase):
    def test_settings_round_trip_keeps_dat_master(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'settings.json'
            settings = Settings(dat_master=DatMasterSettings(
                spar_position_pct=38., trailing_distance_mm=56.))
            save_settings(path, settings)
            self.assertEqual(load_settings(path), settings)
            data = json.loads(path.read_bytes())
            self.assertEqual(data['dat_master']['trailing_distance_mm'], 56.)

    def test_old_settings_file_without_dat_master_loads_unset(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'settings.json'
            path.write_text(json.dumps(
                dict(schema_version=1, secondary_structure={}, gcode={})),
                encoding='utf-8')
            self.assertEqual(load_settings(path).dat_master, DatMasterSettings())


if __name__ == '__main__':
    unittest.main()
