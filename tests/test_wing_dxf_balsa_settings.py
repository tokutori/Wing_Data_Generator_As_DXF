"""Verify shared secondary structure dimensions and measured label data."""

from dataclasses import FrozenInstanceError
import hashlib
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wing_dxf.balsa_settings import BalsaSettings
from wing_dxf.export import encode_part
from wing_dxf.geometry import plan_parts, read_wing

from tests.example_settings import dummy_label
from tests.example_settings import example_balsa


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'wing_dxf'
SAMPLE = PACKAGE / 'examples' / 'sample-rib-07.json'



def load(path):
    return json.loads(path.read_bytes())


def line_distance(point, line):
    x, y, _ = point
    ax, ay, _ = line['start']
    bx, by, _ = line['end']
    return abs((bx - ax) * (y - ay) - (by - ay) * (x - ax)) / math.hypot(bx - ax, by - ay)


class BalsaSettingsTests(unittest.TestCase):
    def test_example_dxf_hashes_match_for_explicit_and_shared_strokes(self):
        expected = load(PACKAGE / 'benchmark.json')['output_sha256']
        data = load(SAMPLE)
        without_label = {key: value for key, value in data.items() if key != 'simplex'}
        for source in (data, without_label):
            wing = read_wing(source, example_balsa())
            actual = {part.kind: hashlib.sha256(encode_part(part, example_balsa())).hexdigest()
                      for part in plan_parts(wing)}
            self.assertEqual(actual, expected)

    def test_shared_settings_dimensions_are_finite_and_immutable(self):
        for overrides in (
                dict(stringer_offset_mm=0),
                dict(hole_diameter_mm=True),
                dict(triangle_offset_mm='15'),
                dict(triangle_rectangle_width_mm=float('nan')),
                dict(triangle_rectangle_depth_mm=float('inf')),
                dict(triangle_upper_distance_mm=-90),
                dict(triangle_lower_distance_mm=10**500),
                dict(triangle_upper_hole_shift_mm=-1),
                dict(plate_thickness_mm=0),
                dict(label_catalog_path=42)):
            with self.subTest(overrides=list(overrides)), self.assertRaises(ValueError):
                BalsaSettings(**overrides)
        settings = BalsaSettings(triangle_upper_hole_shift_mm=0)
        with self.assertRaises(FrozenInstanceError):
            settings.triangle_offset_mm = 14
        self.assertEqual(settings.triangle_upper_hole_shift_mm, 0.)

    def test_custom_dimensions_apply_to_both_balsa_parts_and_rib(self):
        data = load(SAMPLE)
        settings = example_balsa(
            stringer_offset_mm=27, hole_diameter_mm=4.0, triangle_offset_mm=16,
            triangle_rectangle_width_mm=5.4, triangle_rectangle_depth_mm=6.4,
            triangle_upper_distance_mm=95, triangle_lower_distance_mm=45,
            triangle_upper_hole_shift_mm=10, plate_thickness_mm=2.5)
        wing = read_wing(data, settings)
        support, triangle, cnc = plan_parts(wing)
        self.assertEqual([part.thickness_mm for part in (support, triangle, cnc)], [2.5, 2.5, 10])

        for point in support.outline:
            self.assertLessEqual(line_distance(point, wing.guides['stringer']), 2.7 + wing.tolerance)
        cap_edges = sum(
            all(math.isclose(line_distance(point, wing.guides['stringer']), 2.7, abs_tol=wing.tolerance)
                for point in edge)
            for edge in zip(support.outline, support.outline[1:] + support.outline[:1]))
        self.assertEqual(cap_edges, 2)

        rectangle, = triangle.cutouts
        self.assertAlmostEqual(math.dist(rectangle[0], rectangle[1]) * 10, 5.4)
        self.assertAlmostEqual(math.dist(rectangle[1], rectangle[2]) * 10, 6.4)
        short_side_midpoint = tuple((a + b) / 2 for a, b in zip(*rectangle[:2]))
        self.assertAlmostEqual(line_distance(short_side_midpoint, wing.guides['trailing']) * 10, 16)
        apex = tuple(wing.guides['chord']['end'])
        self.assertIn(list(apex), triangle.outline)
        self.assertAlmostEqual(math.dist(apex, triangle.outline[0]) * 10, 95)
        self.assertAlmostEqual(math.dist(triangle.outline[0], triangle.outline[-1]) * 10, 45)

        expected_cnc_holes = {
            (tuple(hole['center']), hole['radius_cm'])
            for hole in wing.original_holes + support.holes + triangle.holes
        }
        self.assertEqual({hole['radius_cm'] for hole in support.holes + triangle.holes}, {.2})
        self.assertEqual(len(cnc.holes), len(wing.original_holes) + 4)
        self.assertEqual({(tuple(hole['center']), hole['radius_cm']) for hole in cnc.holes},
                         expected_cnc_holes)

    def test_triangle_upper_shift_is_applied_to_the_stroke_placement(self):
        wing = read_wing(load(SAMPLE), example_balsa())
        standard = plan_parts(wing)[1]
        alternate = plan_parts(wing, example_balsa(triangle_upper_hole_shift_mm=9))[1]
        self.assertEqual(standard.outline, alternate.outline)
        self.assertEqual(standard.cutouts, alternate.cutouts)
        self.assertEqual(standard.marking, alternate.marking)
        self.assertEqual(standard.holes[1], alternate.holes[1])
        original, shifted = standard.holes[0], alternate.holes[0]
        self.assertEqual(original['side'], 'upper')
        forward = [a - b for a, b in zip(standard.cutouts[0][2], standard.cutouts[0][1])]
        forward_length = math.sqrt(sum(value ** 2 for value in forward))
        for before, after, direction in zip(original['center'], shifted['center'], forward):
            self.assertAlmostEqual(after - before, direction / forward_length * .1)

    def test_no_implicit_labels_without_external_catalog(self):
        # Issue #103: labels extended to 20; 21+ is label-less ([]),
        # not a failure.
        settings = BalsaSettings()
        for number in range(1, 21):
            self.assertFalse(settings.strokes_for(number, 0.))
        self.assertEqual(settings.strokes_for(21, 0.), [])

    def test_external_catalog_reuses_exact_measured_strokes(self):
        data = load(SAMPLE)
        labels = {str(n): dummy_label(n) for n in (7, 14)}
        explicit = labels['7']
        data['simplex'] = explicit
        # Only a user-provided catalog supplies the missing mark.
        fourteenth = json.loads(json.dumps(labels['14']))
        fourteenth['strokes'] = [
            [[x + 0.01, y, z] for x, y, z in stroke]
            for stroke in fourteenth['strokes']]
        ninth = fourteenth
        missing_label = {key: value for key, value in data.items()
                         if key != 'simplex'}
        missing_label['name'] = 'サンプル番翼-14マスター'
        self.assertFalse(read_wing(missing_label).strokes)
        with tempfile.TemporaryDirectory() as directory:
            catalog_path = Path(directory) / '実測線.json'
            catalog = dict(schema_version=1, units='cm', labels={'14': ninth})
            catalog_path.write_text(json.dumps(catalog), encoding='utf-8')
            settings = BalsaSettings(label_catalog_path=str(catalog_path))
            reads = []
            original_read = Path.read_bytes

            def record_read(path):
                if path == catalog_path:
                    reads.append(path)
                return original_read(path)

            with patch.object(Path, 'read_bytes', record_read):
                self.assertEqual(read_wing(missing_label, settings).strokes,
                                 [tuple(map(tuple, stroke)) for stroke in ninth['strokes']])
                self.assertEqual(read_wing(data, settings).strokes,
                                 [tuple(map(tuple, stroke)) for stroke in explicit['strokes']])
                self.assertEqual(reads, [catalog_path])
            with self.assertRaises(TypeError):
                settings.label_catalog[9] = ()

    def test_explicit_source_strokes_are_validated_before_catalog(self):
        data = load(SAMPLE)
        data['simplex'] = dummy_label(7)
        with tempfile.TemporaryDirectory() as directory:
            settings = BalsaSettings(label_catalog_path=str(Path(directory) / 'missing.json'))
            self.assertEqual(read_wing(data, settings).strokes, read_wing(data).strokes)
            with self.assertRaisesRegex(ValueError, 'JSONオブジェクト'):
                read_wing(dict(data, simplex=None), settings)
            del data['simplex']
            with self.assertRaisesRegex(ValueError, '読み取れません'):
                read_wing(data, settings)

    def test_external_catalog_does_not_accept_unapproved_scaled_strokes(self):
        bundled = dummy_label(9)
        label = dict(bundled, height_mm=8)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '実測線.json'
            path.write_text(json.dumps(dict(schema_version=1, units='cm', labels={'9': label})),
                            encoding='utf-8')
            settings = BalsaSettings(label_catalog_path=str(path))
            with self.assertRaisesRegex(ValueError, '9番.*高さ10 mm'):
                _ = settings.label_catalog
