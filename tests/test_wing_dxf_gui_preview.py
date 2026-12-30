"""Tests for the graphical dat-master settings preview conversions."""

import math
import unittest

from wing_dxf import preview_geometry as pg
from wing_dxf.dat_master import DatMasterSettings

from tests.example_settings import example_design


class PreviewGeometryTests(unittest.TestCase):
    def setUp(self):
        self.settings = example_design(
            spar_position_pct=38., spar_diameter_mm=34.,
            spar_hole_offset_mm=0., spar_chord_offset_mm=0.,
            stringer2_position_pct=58., stringer3_position_pct=84.,
            trailing_distance_mm=56.)
        self.geometry = pg.master_geometry(pg.preview_master(self.settings))
        self.leading, self.apex = self.geometry['chord_reference']
        self.inner_apex = self.geometry['apex']

    def test_preview_points_are_normalized(self):
        points = pg.load_preview_points()
        self.assertGreater(len(points), 100)
        xs = [point[0] for point in points]
        self.assertAlmostEqual(min(xs), 0.)
        self.assertAlmostEqual(max(xs), 1.)

    def test_spar_center_projects_to_the_position(self):
        pct = pg.position_pct(self.geometry['spar_center'],
                              self.leading, self.apex)
        # Exact up to the plan's interpolation residue (here
        # 0.0002 percentage points, far inside the 0.01 mm
        # precision guarantee).
        self.assertAlmostEqual(pct, 38., delta=0.001)

    def test_spar_diameter_round_trip(self):
        center = self.geometry['spar_center']
        rim = (center[0] + self.geometry['spar_radius_cm'], center[1])
        self.assertAlmostEqual(pg.spar_diameter_mm(center, rim), 34., places=6)
        self.assertAlmostEqual(self.geometry['spar_radius_cm'], 1.7)

    def test_stringer_midpoint_projects_to_the_position(self):
        # The guide endpoints are the notch bottom-edge midpoints
        # (Issue #84); their midpoint projects to the notch station
        # up to the shift the 5 mm inset introduces along the chord
        # (here 0.05 percentage points).
        start, end = self.geometry['stringer']
        middle = ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
        pct = pg.position_pct(middle, self.leading, self.apex)
        self.assertAlmostEqual(pct, 58., delta=0.2)

    def test_trailing_endpoints_are_at_the_distance(self):
        for endpoint in self.geometry['trailing']:
            distance = pg.trailing_distance_mm(endpoint, self.inner_apex)
            self.assertAlmostEqual(distance, 56., places=6)

    def test_chord_fraction_endpoints(self):
        self.assertAlmostEqual(
            pg.chord_fraction(self.leading, self.leading, self.apex), 0.)
        self.assertAlmostEqual(
            pg.chord_fraction(self.apex, self.leading, self.apex), 1.)

    def test_clamps(self):
        self.assertEqual(pg.clamp_pct(-3.), 0.5)
        self.assertEqual(pg.clamp_pct(140.), 99.5)
        self.assertEqual(pg.clamp_diameter_mm(0.), 1.)
        self.assertEqual(pg.clamp_trailing_mm(1000.), 400.)

    def test_dragged_values_rebuild_the_same_geometry(self):
        # Simulate a spar drag: read the percentage off a point moved
        # along the chord, rebuild, and confirm the hole follows.
        moved = (self.leading[0] + 0.4 * (self.apex[0] - self.leading[0]),
                 self.leading[1] + 0.4 * (self.apex[1] - self.leading[1]))
        pct = pg.clamp_pct(pg.position_pct(moved, self.leading, self.apex))
        self.assertAlmostEqual(pct, 40., places=6)
        rebuilt = pg.master_geometry(pg.preview_master(example_design(
            spar_position_pct=pct, spar_diameter_mm=34.,
            spar_hole_offset_mm=0., spar_chord_offset_mm=0.,
            stringer2_position_pct=58., stringer3_position_pct=84.,
            trailing_distance_mm=56.)))
        self.assertAlmostEqual(
            pg.position_pct(rebuilt['spar_center'], self.leading, self.apex),
            40., delta=0.001)
        self.assertTrue(math.isfinite(rebuilt['spar_center'][0]))


if __name__ == '__main__':
    unittest.main()
