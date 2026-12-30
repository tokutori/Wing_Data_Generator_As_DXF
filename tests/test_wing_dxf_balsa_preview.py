"""Tests for the graphical secondary-structure preview conversions."""

import math
import unittest

from wing_dxf import preview_geometry as pg
from wing_dxf.balsa_settings import BalsaSettings
from wing_dxf.dat_master import DatMasterSettings

from tests.example_settings import (
    example_balsa, example_design, example_kwargs, example_nesting)


class BalsaPreviewTests(unittest.TestCase):
    def setUp(self):
        self.balsa = example_balsa(
            stringer_offset_mm=13., hole_diameter_mm=4.2,
            triangle_offset_mm=29., triangle_rectangle_width_mm=9.,
            triangle_rectangle_depth_mm=11., triangle_upper_distance_mm=118.,
            triangle_lower_distance_mm=72., triangle_upper_hole_shift_mm=9.,
            plate_thickness_mm=3.)
        self.strip = pg.strip_preview(example_design(), self.balsa)
        self.geometry = pg.triangle_preview(example_design(), self.balsa)

    def test_offset_lines_are_at_the_setting(self):
        for segment in self.strip['offsets']:
            middle = ((segment[0][0] + segment[1][0]) / 2,
                      (segment[0][1] + segment[1][1]) / 2)
            distance = pg.line_distance_mm(middle, *self.strip['stringer'])
            self.assertAlmostEqual(distance, 13., places=5)

    def test_support_hole_diameter(self):
        self.assertTrue(self.strip['support_holes'])
        for _center, radius in self.strip['support_holes']:
            self.assertAlmostEqual(radius * 20., 4.2, places=6)

    def test_rectangle_dimensions(self):
        corners = self.geometry['rectangle']
        self.assertAlmostEqual(math.dist(corners[0], corners[1]) * 10., 9.,
                               places=5)
        self.assertAlmostEqual(math.dist(corners[1], corners[2]) * 10., 11.,
                               places=5)
        near_middle = ((corners[0][0] + corners[1][0]) / 2,
                       (corners[0][1] + corners[1][1]) / 2)
        offset = pg.triangle_offset_mm(near_middle, self.geometry['rect_foot'],
                                       self.geometry['rect_normal'])
        self.assertAlmostEqual(offset, 29., places=5)
        far_middle = ((corners[2][0] + corners[3][0]) / 2,
                      (corners[2][1] + corners[3][1]) / 2)
        depth = pg.rectangle_depth_mm(far_middle, self.geometry['rect_end'],
                                      self.geometry['rect_normal'])
        self.assertAlmostEqual(depth, 11., places=5)
        side_middle = ((corners[1][0] + corners[2][0]) / 2,
                       (corners[1][1] + corners[2][1]) / 2)
        width = pg.rectangle_width_mm(side_middle, self.geometry['rect_end'],
                                      self.geometry['rect_across'])
        self.assertAlmostEqual(width, 9., places=5)

    def test_region_distances(self):
        upper = pg.point_distance_mm(self.geometry['upper_point'],
                                     self.geometry['apex'])
        self.assertAlmostEqual(upper, 118., places=5)
        lower = pg.point_distance_mm(self.geometry['lower_point'],
                                     self.geometry['upper_point'])
        self.assertAlmostEqual(lower, 72., places=5)

    def test_upper_hole_is_identified(self):
        index = self.geometry['upper_hole_index']
        self.assertIsNotNone(index)
        self.assertEqual(len(self.geometry['triangle_holes']), 2)

    def test_shift_delta_sign(self):
        leading, apex = self.geometry['leading'], self.geometry['apex']
        toward_le = ((leading[0] + apex[0]) / 2, (leading[1] + apex[1]) / 2)
        delta = pg.shift_delta_mm(apex, toward_le, leading, apex)
        self.assertGreater(delta, 0.)
        zero = pg.shift_delta_mm(apex, apex, leading, apex)
        self.assertEqual(zero, 0.)

    def test_clamps(self):
        self.assertEqual(pg.clamp_positive_mm(-1., 200.), 0.5)
        self.assertEqual(pg.clamp_positive_mm(999., 200.), 200.)
        self.assertEqual(pg.clamp_shift_mm(-2.), 0.)
        self.assertEqual(pg.clamp_shift_mm(140.), 100.)

    def test_parts_are_planned_independently(self):
        # A rectangle far too wide breaks only the triangle plan.
        broken_triangle = example_balsa(triangle_rectangle_width_mm=300.)
        with self.assertRaises(ValueError):
            pg.triangle_preview(example_design(), broken_triangle)
        strip = pg.strip_preview(example_design(), broken_triangle)
        self.assertTrue(strip['strip'])
        # An offset beyond the airfoil breaks only the strip plan.
        broken_strip = example_balsa(stringer_offset_mm=400.)
        with self.assertRaises(ValueError):
            pg.strip_preview(example_design(), broken_strip)
        triangle = pg.triangle_preview(example_design(), broken_strip)
        self.assertTrue(triangle['triangle'])


if __name__ == '__main__':
    unittest.main()
