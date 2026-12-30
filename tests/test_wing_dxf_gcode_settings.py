"""Pure preparation records; no CAM, filesystem publication or machine calls."""

import copy
from dataclasses import asdict
import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from wing_dxf.gcode_settings import GCodeSettings, plan_gcode, render_gcode_preparation
from wing_dxf.geometry import Part



class GCodePreparationTests(unittest.TestCase):
    def setUp(self):
        self.small = dict(index=0, center=[2., 4., 0.], radius_cm=.5)
        self.large = dict(index=1, center=[8., 5., 0.], radius_cm=2.)
        self.alignment = dict(index=2, center=[10., 2., 0.], radius_cm=.2)
        self.wing = NS(name='デモ番翼-7マスター', source=dict(id='original-source', version=7),
                       original_holes=[self.small, self.large])
        self.cnc = Part('cnc', [(0.,0.,0.), (12.,0.,0.), (12.,10.,0.), (0.,10.,0.)],
                        [copy.deepcopy(self.alignment), copy.deepcopy(self.large), copy.deepcopy(self.small)], 10)

    def plan(self, index=None, **settings):
        return plan_gcode(self.wing, self.cnc, GCodeSettings(emit=True, **settings), index)

    def test_settings_round_trip_matches_gui_asdict_and_does_not_access_filesystem(self):
        settings = GCodeSettings(True, 1, '/not-created/nc-planned')
        with patch.object(Path, 'mkdir', side_effect=AssertionError('no filesystem writes')):
            restored = GCodeSettings.from_dict(json.loads(json.dumps(asdict(settings))))
            result = plan_gcode(self.wing, self.cnc, restored, 0)
        self.assertEqual(settings, restored)
        self.assertEqual(settings.to_dict(), asdict(settings))
        self.assertEqual(result['planned_directory'], '/not-created/nc-planned')
        self.assertFalse(result['planned_directory_verified'])
        self.assertEqual(GCodeSettings.from_dict(), GCodeSettings())
        self.assertIsNone(GCodeSettings(planned_directory=' ').planned_directory)

    def test_bad_settings_are_rejected_instead_of_coercing_strings_or_boolean_axes(self):
        cases = [dict(emit='false'), dict(origin_side=True), dict(origin_side=1.),
                 dict(origin_side=0), dict(planned_directory=123), dict(planned_directory='bad\0path')]
        for value in cases:
            with self.subTest(value=value), self.assertRaises(ValueError):
                GCodeSettings.from_dict(value)
        with self.assertRaises(ValueError):
            GCodeSettings.from_dict(dict(emit=True, unexpected=True))

    def test_missing_index_never_chooses_largest_or_only_circle(self):
        for holes in ([self.small, self.large], [self.small]):
            with self.subTest(count=len(holes)):
                self.wing.original_holes = holes
                result = self.plan()
                self.assertEqual(result['status'], 'needs_spar_hole')
                self.assertIsNone(result['origin'])
                self.assertIn('CNC用DXFは保存できます', result['message'])

    def test_explicit_original_index_controls_origin_despite_different_cnc_order(self):
        result = self.plan(0)
        self.assertEqual(result['status'], 'preparation_only')
        self.assertEqual(result['origin']['spar_hole_index'], 0)
        self.assertEqual(result['origin']['cnc_hole_index'], 2)
        self.assertEqual(result['origin']['point_mm'], [20., 35., 0.])
        self.assertEqual(result['origin']['diameter_mm'], 10.)
        self.assertFalse(result['origin']['fusion_model_frame_verified'])
        self.assertEqual(self.plan(0, origin_side=1)['origin']['point_mm'], [20., 45., 0.])

    def test_invalid_or_added_hole_index_produces_a_review_result_without_blocking_dxf(self):
        for index in (-1, 2, 99, True, '0', .0):
            with self.subTest(index=index):
                result = self.plan(index)
                self.assertEqual(result['status'], 'needs_spar_hole')
                self.assertIsNone(result['origin'])
                self.assertIn('CNC用DXFの保存は継続できます', result['message'])

    def test_changed_or_duplicate_target_circle_is_not_silently_matched_by_tolerance(self):
        self.cnc.holes[2]['center'][0] += 1.e-12
        self.assertEqual(self.plan(0)['status'], 'needs_spar_hole')
        self.cnc.holes[2] = copy.deepcopy(self.small)
        self.cnc.holes.append(copy.deepcopy(self.small))
        self.assertEqual(self.plan(0)['status'], 'needs_spar_hole')

    def test_plan_retains_all_inner_shapes_then_outer_without_claiming_a_toolpath(self):
        cnc = Part('cnc', self.cnc.outline, self.cnc.holes, 10,
                   cutouts=[[(1.,1.,0.), (2.,1.,0.), (2.,2.,0.), (1.,2.,0.)]])
        result = plan_gcode(self.wing, cnc, GCodeSettings(True), 0)
        self.assertEqual([entry['role'] for entry in result['contours']], ['inner'] * 4 + ['outer'])
        self.assertEqual([entry['order'] for entry in result['contours']], list(range(1, 6)))
        for key in ('toolpath_generated', 'generated_gcode', 'cam_created', 'ready_to_machine'):
            self.assertIs(result[key], False)
        self.assertTrue(result['stop_before_post'])
        self.assertFalse(result['reference_preset']['applied'])
        self.assertTrue(all(value is None for value in result['reference_preset']['unspecified'].values()))
        json.dumps(result, ensure_ascii=False, allow_nan=False)

    def test_disabled_setting_and_document_have_honest_output_scope(self):
        disabled = plan_gcode(self.wing, self.cnc, GCodeSettings())
        self.assertEqual(disabled['status'], 'not_requested')
        self.assertIsNone(disabled['origin'])
        result = self.plan(0)
        before = copy.deepcopy((self.wing.original_holes, self.cnc.holes, self.wing.source))
        text = render_gcode_preparation(result)
        self.assertIn('NC出力なし', text)
        self.assertIn('CAM・工具経路・G-codeを作成した結果ではありません', text)
        self.assertIn('(20, 35, 0)', text)
        self.assertIn('例示の参照値', text)
        self.assertEqual(before, (self.wing.original_holes, self.cnc.holes, self.wing.source))
        self.assertIn('原点: 未設定', render_gcode_preparation(self.plan()))

    def test_balsa_or_unserializable_provenance_is_rejected(self):
        with self.assertRaises(ValueError):
            plan_gcode(self.wing, Part('balsa', self.cnc.outline, [], 2), GCodeSettings(True), 0)
        self.wing.source['native'] = object()
        with self.assertRaises(ValueError):
            self.plan(0)


if __name__ == '__main__':
    unittest.main()
