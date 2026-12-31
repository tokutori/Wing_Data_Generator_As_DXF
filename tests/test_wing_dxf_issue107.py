"""Issue #107: per-process processing-settings JSON inputs.

Requirement: separate JSON inputs for the rib generation
process, the triangle-balsa generation process and the
support-balsa generation process.  The unified
``wing-dxf-processing-settings`` and the conversion request stay.
Common items (hole_diameter_mm, plate_thickness_mm,
label_catalog_path, nesting) are accepted by all three kinds;
several files merge item by item, and an item specified with
different values is ambiguous and not applied.
"""

import json
from pathlib import Path
import shutil
import tempfile
import unittest

from wing_dxf.adapters import (
    PROCESSING_KIND, RIB_PROCESSING_KIND,
    SUPPORT_BALSA_PROCESSING_KIND,
    TRIANGLE_BALSA_PROCESSING_KIND, Processing, RequestError,
    dump_processing_settings, is_processing_settings,
    merge_processing_inputs, parse_processing_settings,
    processing_kind)
from wing_dxf.balsa_settings import BalsaSettings
from wing_dxf.dat_master import DatMasterSettings
from wing_dxf.export import export_wings
from wing_dxf.nesting import NestingSettings

from tests.example_settings import (
    example_balsa, example_design, example_kwargs, example_nesting)

EXAMPLES = Path(__file__).resolve().parents[1] / 'wing_dxf' / 'examples'


def document(kind, processing):
    return dict(kind=kind, schema_version=1, processing=processing)


class ExportCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.root = Path(self.folder)
        shutil.copy(EXAMPLES / 'team_b' / 'ribs.csv',
                    self.root / 'ribs.csv')
        shutil.copy(EXAMPLES / 'team_b' / 'naca3418.dat',
                    self.root / 'naca3418.dat')

    def write_json(self, name, doc):
        path = self.root / name
        path.write_text(json.dumps(doc, ensure_ascii=False),
                        encoding='utf-8')
        return path

    def run_export(self, inputs, **options):
        options.setdefault('balsa_settings', example_balsa())
        options.setdefault('dat_settings', example_design())
        options.setdefault('nesting_settings', example_nesting())
        # Fixture ribs carry explicit TeamID=ORBIT; the PC
        # settings supplied here are owned by that team.
        options.setdefault('settings_team', 'ORBIT')
        destination, wings, errors = export_wings(
            inputs, self.root / 'out', **options)
        manifest = (json.loads((destination / 'manifest.json')
                                .read_text())
                    if destination else None)
        return destination, wings, errors, manifest

    @staticmethod
    def hashes(wings):
        return {o['kind']: o['sha256'] for o in wings[0]['outputs']}

    @staticmethod
    def thicknesses(wings):
        return {o['thickness_mm'] for o in wings[0]['outputs']
                if o['kind'] in ('balsa', 'triangle')}


class ParseRuleTests(unittest.TestCase):
    def test_each_kind_accepts_its_own_and_common_fields(self):
        rib = parse_processing_settings(document(
            RIB_PROCESSING_KIND,
            dict(design=dict(pipe_enabled=False),
                 balsa=dict(plate_thickness_mm=3.0),
                 nesting=None)))
        self.assertEqual(rib.design, dict(pipe_enabled=False))
        self.assertEqual(rib.balsa, dict(plate_thickness_mm=3.0))
        self.assertIsNone(rib.nesting)
        triangle = parse_processing_settings(document(
            TRIANGLE_BALSA_PROCESSING_KIND,
            dict(balsa=dict(triangle_upper_distance_mm=70.0,
                            hole_diameter_mm=5.0))))
        self.assertEqual(triangle.balsa['triangle_upper_distance_mm'],
                         70.0)
        support = parse_processing_settings(document(
            SUPPORT_BALSA_PROCESSING_KIND,
            dict(balsa=dict(stringer_offset_mm=25.0,
                            label_catalog_path=None))))
        self.assertEqual(support.balsa['stringer_offset_mm'], 25.0)

    def test_fields_of_another_process_are_unknown(self):
        cases = [
            # Triangle kind must not carry the support field.
            (TRIANGLE_BALSA_PROCESSING_KIND,
             dict(balsa=dict(stringer_offset_mm=25.0))),
            # Support kind must not carry triangle fields.
            (SUPPORT_BALSA_PROCESSING_KIND,
             dict(balsa=dict(triangle_offset_mm=10.0))),
            # Rib kind must not carry balsa-process fields.
            (RIB_PROCESSING_KIND,
             dict(balsa=dict(stringer_offset_mm=25.0))),
            (RIB_PROCESSING_KIND,
             dict(balsa=dict(triangle_offset_mm=10.0))),
            # Balsa kinds must not carry design.
            (TRIANGLE_BALSA_PROCESSING_KIND,
             dict(design=dict(pipe_enabled=False))),
            (SUPPORT_BALSA_PROCESSING_KIND,
             dict(design=dict(pipe_enabled=False))),
        ]
        for kind, processing in cases:
            with self.subTest(kind=kind, processing=processing):
                with self.assertRaises(RequestError) as caught:
                    parse_processing_settings(
                        document(kind, processing))
                self.assertEqual(caught.exception.code,
                                 'input_unknown_fields')

    def test_kinds_are_recognised_and_unified_still_works(self):
        for kind in (PROCESSING_KIND, RIB_PROCESSING_KIND,
                     TRIANGLE_BALSA_PROCESSING_KIND,
                     SUPPORT_BALSA_PROCESSING_KIND):
            data = document(kind, dict(balsa=dict(
                plate_thickness_mm=2.0)))
            self.assertTrue(is_processing_settings(data))
            self.assertEqual(processing_kind(data), kind)
        unified = parse_processing_settings(document(
            PROCESSING_KIND,
            dict(balsa=dict(stringer_offset_mm=25.0,
                            triangle_offset_mm=10.0),
                 design=dict(pipe_enabled=False))))
        self.assertEqual(unified.balsa['stringer_offset_mm'], 25.0)
        self.assertEqual(unified.design, dict(pipe_enabled=False))

    def test_dump_round_trip_per_kind(self):
        cases = [
            (RIB_PROCESSING_KIND,
             Processing(design=dict(pipe_enabled=False),
                        balsa=dict(plate_thickness_mm=3.0),
                        nesting=None)),
            (TRIANGLE_BALSA_PROCESSING_KIND,
             Processing(balsa=dict(triangle_upper_distance_mm=70.0,
                                   plate_thickness_mm=3.0))),
            (SUPPORT_BALSA_PROCESSING_KIND,
             Processing(balsa=dict(stringer_offset_mm=25.0),
                        nesting=example_nesting())),
        ]
        for kind, processing in cases:
            with self.subTest(kind=kind):
                doc = json.loads(json.dumps(
                    dump_processing_settings(processing, kind=kind)))
                self.assertEqual(doc['kind'], kind)
                restored = parse_processing_settings(doc)
                self.assertEqual(restored.balsa, processing.balsa)
                self.assertEqual(restored.design, processing.design)
                self.assertEqual(restored.nesting, processing.nesting)
        # Writing another process's field under a kind is refused.
        with self.assertRaises(RequestError):
            dump_processing_settings(
                Processing(balsa=dict(stringer_offset_mm=25.0)),
                kind=TRIANGLE_BALSA_PROCESSING_KIND)


class MergeTests(unittest.TestCase):
    def test_item_merge_and_conflict(self):
        merged, diagnostics = merge_processing_inputs([
            ('a.json', TRIANGLE_BALSA_PROCESSING_KIND, Processing(
                balsa=dict(triangle_upper_distance_mm=70.0,
                           plate_thickness_mm=5.0))),
            ('b.json', SUPPORT_BALSA_PROCESSING_KIND, Processing(
                balsa=dict(stringer_offset_mm=25.0,
                           plate_thickness_mm=6.0))),
        ])
        self.assertEqual(merged.balsa, dict(
            triangle_upper_distance_mm=70.0,
            stringer_offset_mm=25.0))
        self.assertEqual([code for code, _ in diagnostics],
                         ['input_ambiguous_processing'])
        self.assertIn('plate_thickness_mm', diagnostics[0][1])

    def test_same_value_and_nesting_conflict(self):
        merged, diagnostics = merge_processing_inputs([
            ('a.json', RIB_PROCESSING_KIND, Processing(
                balsa=dict(plate_thickness_mm=5.0), nesting=None)),
            ('b.json', SUPPORT_BALSA_PROCESSING_KIND, Processing(
                balsa=dict(plate_thickness_mm=5.0),
                nesting=example_nesting())),
        ])
        self.assertEqual(merged.balsa, dict(plate_thickness_mm=5.0))
        from wing_dxf.adapters import _ABSENT
        self.assertIs(merged.nesting, _ABSENT)
        self.assertEqual([code for code, _ in diagnostics],
                         ['input_ambiguous_processing'])


class ExportTests(ExportCase):
    def test_three_kinds_together_reach_each_part(self):
        # Baseline with GUI/CLI settings only.
        _, base_wings, base_errors, _ = self.run_export(
            [self.root / 'ribs.csv'])
        self.assertEqual(base_errors, [])
        base = self.hashes(base_wings)

        # Parameter-CSV route so the rib design (pipe hole off)
        # is observable in the pipe-hole tracking.
        shutil.copy(EXAMPLES / 'ribs_from_dat.csv',
                    self.root / 'param.csv')
        rib = self.write_json('rib.json', document(
            RIB_PROCESSING_KIND,
            dict(design=dict(pipe_enabled=False),
                 balsa=dict(plate_thickness_mm=5.0))))
        triangle = self.write_json('triangle.json', document(
            TRIANGLE_BALSA_PROCESSING_KIND,
            dict(balsa=dict(triangle_rectangle_depth_mm=8.0,
                            plate_thickness_mm=5.0))))
        support = self.write_json('support.json', document(
            SUPPORT_BALSA_PROCESSING_KIND,
            dict(balsa=dict(stringer_offset_mm=30.0,
                            plate_thickness_mm=5.0))))
        _, wings, errors, manifest = self.run_export(
            [self.root / 'param.csv', rib, triangle, support])
        self.assertEqual(errors, [])
        # Rib process: pipe hole disabled by design.
        self.assertEqual(
            manifest['pipe_hole_tracking'][0]['reason'],
            'no_pipe_hole')
        # Common item, same value in all three: applied.
        self.assertEqual(self.thicknesses(wings), {5.0})
        # Triangle and support geometry follow their own JSON.
        hashes = self.hashes(wings)
        self.assertNotEqual(hashes['triangle'], base['triangle'])
        self.assertNotEqual(hashes['balsa'], base['balsa'])
        # Manifest and notices record each kind.
        # Shared manifest records input numbers, not file names.
        self.assertEqual(
            manifest['processing_settings_inputs'],
            [dict(kind=RIB_PROCESSING_KIND, input_index=2),
             dict(kind=TRIANGLE_BALSA_PROCESSING_KIND,
                  input_index=3),
             dict(kind=SUPPORT_BALSA_PROCESSING_KIND,
                  input_index=4)])
        self.assertEqual(manifest['processing_settings_input'],
                         [2, 3, 4])
        notices = ' '.join(manifest['notices'])
        for label in ('リブ生成処理設定JSON',
                      '三角バルサ生成処理設定JSON',
                      '補強用バルサ生成処理設定JSON'):
            self.assertIn(label, notices)

    def test_common_conflict_drops_only_that_item(self):
        _, base_wings, _, _ = self.run_export([self.root / 'ribs.csv'])
        base = self.hashes(base_wings)
        triangle = self.write_json('triangle.json', document(
            TRIANGLE_BALSA_PROCESSING_KIND,
            dict(balsa=dict(plate_thickness_mm=5.0))))
        support = self.write_json('support.json', document(
            SUPPORT_BALSA_PROCESSING_KIND,
            dict(balsa=dict(stringer_offset_mm=30.0,
                            plate_thickness_mm=6.0))))
        _, wings, errors, manifest = self.run_export(
            [self.root / 'ribs.csv', triangle, support],
            balsa_settings=example_balsa(plate_thickness_mm=2.0))
        self.assertTrue(any(
            error['code'] == 'input_ambiguous_processing'
            for error in errors))
        # Conflicting thickness falls back to GUI/CLI settings;
        # the support item still applies.
        self.assertEqual(self.thicknesses(wings), {2.0})
        self.assertNotEqual(self.hashes(wings)['balsa'],
                            base['balsa'])

    def test_unified_and_per_process_merge(self):
        _, base_wings, _, _ = self.run_export([self.root / 'ribs.csv'])
        base = self.hashes(base_wings)
        unified = self.write_json('processing.json', document(
            PROCESSING_KIND,
            dict(balsa=dict(plate_thickness_mm=5.0,
                            stringer_offset_mm=30.0))))
        support = self.write_json('support.json', document(
            SUPPORT_BALSA_PROCESSING_KIND,
            dict(balsa=dict(stringer_offset_mm=25.0))))
        _, wings, errors, manifest = self.run_export(
            [self.root / 'ribs.csv', unified, support])
        self.assertTrue(any(
            error['code'] == 'input_ambiguous_processing'
            for error in errors))
        # Non-conflicting unified item applies; the conflicting
        # stringer offset does not, so support geometry is the
        # baseline one.
        self.assertEqual(self.thicknesses(wings), {5.0})
        self.assertEqual(self.hashes(wings)['balsa'], base['balsa'])
        self.assertEqual(
            [entry['kind']
             for entry in manifest['processing_settings_inputs']],
            [PROCESSING_KIND, SUPPORT_BALSA_PROCESSING_KIND])

    def test_disallowed_field_reports_unknown_and_stops(self):
        # An explicit processing input that fails to parse stops
        # generation; PC settings never fill in (the review review).
        bad = self.write_json('triangle.json', document(
            TRIANGLE_BALSA_PROCESSING_KIND,
            dict(balsa=dict(stringer_offset_mm=25.0))))
        destination, wings, errors, manifest = self.run_export(
            [self.root / 'ribs.csv', bad])
        self.assertTrue(any(
            error['code'] == 'input_unknown_fields'
            for error in errors))
        self.assertIsNone(destination)
        self.assertEqual(wings, [])

    def test_bundled_examples_together(self):
        inputs = [self.root / 'ribs.csv'] + [
            EXAMPLES / 'team_b' / name for name in (
                'rib_processing.json',
                'triangle_balsa_processing.json',
                'support_balsa_processing.json')]
        _, wings, errors, manifest = self.run_export(inputs)
        self.assertEqual(errors, [])
        self.assertEqual(len(wings), 1)
        self.assertEqual(
            [entry['kind']
             for entry in manifest['processing_settings_inputs']],
            [RIB_PROCESSING_KIND, TRIANGLE_BALSA_PROCESSING_KIND,
             SUPPORT_BALSA_PROCESSING_KIND])


if __name__ == '__main__':
    unittest.main()
