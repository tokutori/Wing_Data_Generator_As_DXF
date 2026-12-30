"""Issue #105: conversion-request JSON and processing settings.

The application is a DXF modifier: shape data and processing
settings are separate inputs.  A conversion-request JSON keeps
``ribs`` (shapes) and ``processing`` apart; a standalone
processing-settings JSON can be selected next to shape inputs.
Priority: per-rib design/label > standalone processing input >
processing embedded in a request > GUI/CLI settings > defaults.
"""

import copy
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from wing_dxf import core
from wing_dxf.adapters import (
    Processing, RequestError, dump_conversion_request,
    dump_processing_settings, is_conversion_request,
    is_processing_settings, parse_conversion_request,
    parse_processing_settings)
from wing_dxf.balsa_settings import BalsaSettings
from wing_dxf.dat_geometry import parse_dat
from wing_dxf.dat_master import DatMasterSettings
from wing_dxf.export import export_wings
from wing_dxf.nesting import NestingSettings

from tests.example_settings import dummy_label
from tests.example_settings import (
    example_balsa, example_design, example_kwargs, example_nesting)

EXAMPLES = Path(__file__).resolve().parents[1] / 'wing_dxf' / 'examples'
# DXF hashes of the bundled synthetic team_b example (NACA 3418,
# 540 mm chord, illustrative defaults).
EXAMPLE_HASHES = {
    'balsa': '273033914f7f8c77536b02002e1d4957021c29323786207e912a75984d43252a',
    'triangle': '12cf3de82aa2277600ba05f4bd113ee7c247447458e3e4a243aaccd11af995f2',
    'cnc': '2f79156cbd3f9c6c79b66d3df165379910f8e69090392fff753d2d9a71287dce'}


def team_request():
    points = parse_dat((EXAMPLES / 'naca3418.dat').read_text())
    strokes = tuple(tuple(map(tuple, line)) for line in dummy_label(7)['strokes'])
    return core.RibRequest(
        core.Identity('ORBIT', 'PANEL-Q', 'ST-07', 'ORBIT-PANEL-Q-07',
                      '7'),
        core.SourceRef('request.json', 1,
                       nesting_scope='ORBIT/PANEL-Q'),
        'airfoil', airfoil=points,
        design=example_design(spar_diameter_mm=38),
        chord_mm=540, label_strokes=strokes)


class ExportCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.root = Path(self.folder)

    def write_json(self, name, document):
        path = self.root / name
        path.write_text(json.dumps(document, ensure_ascii=False),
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


class BundledExampleTests(ExportCase):
    def test_example_matches_example_hashes(self):
        _, wings, errors, manifest = self.run_export(
            [EXAMPLES / 'team_b' / 'conversion_request.json'])
        self.assertEqual(errors, [])
        self.assertEqual(self.hashes(wings), EXAMPLE_HASHES)
        self.assertEqual(manifest['counts']['total_dxf'], 6)
        self.assertEqual(wings[0]['identity']['wing_id'], 'PANEL-Q')

    def test_processing_swap_keeps_shape(self):
        """Same ribs, different processing: only processing changes."""
        document = json.loads(
            (EXAMPLES / 'team_b' / 'conversion_request.json')
            .read_text())
        document['processing']['balsa']['plate_thickness_mm'] = 4.0
        document['processing']['nesting'] = None
        path = self.write_json('request.json', document)
        _, wings, errors, manifest = self.run_export([path])
        self.assertEqual(errors, [])
        # Geometry bytes unchanged; thickness record and nesting
        # follow the swapped processing settings.
        self.assertEqual(self.hashes(wings), EXAMPLE_HASHES)
        self.assertTrue(all(o['thickness_mm'] == 4.0 for o in wings[0]['outputs']
                            if o['kind'] in ('balsa', 'triangle')))
        self.assertEqual(manifest['counts']['nesting_dxf'], 0)


class RoundTripTests(unittest.TestCase):
    def test_memory_json_memory_same_dxf_bytes(self):
        request = team_request()
        options = core.ExecutionOptions(
            balsa=example_balsa(), nesting=example_nesting())
        before = core.convert_ribs([request], options)[0]
        document = dump_conversion_request(
            [request], Processing(nesting=example_nesting()))
        # Through actual JSON text, as a file would carry it.
        document = json.loads(json.dumps(document))
        items, diagnostics, processing = parse_conversion_request(
            document, input_id='request.json')
        self.assertEqual(diagnostics, [])
        self.assertEqual(len(items), 1)
        item = items[0]
        from wing_dxf.adapters import merge_design
        restored = core.RibRequest(
            item.request.identity, item.request.source,
            item.request.kind, airfoil=item.request.airfoil,
            design=merge_design(example_design(), item.design_partial),
            chord_mm=item.request.chord_mm,
            label_strokes=item.label_spec[1])
        after = core.convert_ribs([restored], options)[0]
        self.assertTrue(before.ok and after.ok)
        self.assertEqual(before.dxf, after.dxf)
        self.assertEqual(before.master_dxf, after.master_dxf)

    def test_master_kind_round_trip(self):
        data = json.loads(
            (EXAMPLES / 'sample-rib-07.json').read_text())
        data['name'] = 'ORBIT-PANEL-Q-07'
        strokes = tuple(tuple(map(tuple, line)) for line in dummy_label(7)['strokes'])
        request = core.RibRequest(
            core.Identity('ORBIT', 'PANEL-Q', 'ST-07',
                          'ORBIT-PANEL-Q-07', '7'),
            core.SourceRef('request.json', 1), 'master',
            master=data, label_strokes=strokes)
        document = json.loads(json.dumps(
            dump_conversion_request([request])))
        items, diagnostics, _ = parse_conversion_request(document)
        self.assertEqual(diagnostics, [])
        restored = core.RibRequest(
            items[0].request.identity, items[0].request.source,
            'master', master=items[0].request.master,
            label_strokes=items[0].label_spec[1])
        options = core.ExecutionOptions(balsa=example_balsa())
        self.assertEqual(core.convert_rib(request, options).dxf,
                         core.convert_rib(restored, options).dxf)


class StandaloneProcessingTests(ExportCase):
    def test_standalone_outranks_gui_cli_settings(self):
        shutil.copy(EXAMPLES / 'team_b' / 'ribs.csv',
                    self.root / 'ribs.csv')
        shutil.copy(EXAMPLES / 'team_b' / 'naca3418.dat',
                    self.root / 'naca3418.dat')
        processing = self.write_json(
            'processing.json', dump_processing_settings(Processing(
                balsa=dict(plate_thickness_mm=5.0),
                nesting=None)))
        _, wings, errors, manifest = self.run_export(
            [self.root / 'ribs.csv', processing],
            balsa_settings=example_balsa(plate_thickness_mm=2.0))
        self.assertEqual(errors, [])
        self.assertTrue(all(o['thickness_mm'] == 5.0 for o in wings[0]['outputs']
                            if o['kind'] in ('balsa', 'triangle')))
        self.assertEqual(manifest['counts']['nesting_dxf'], 0)
        # Shared manifest records the input number, not its name.
        self.assertEqual(manifest['processing_settings_input'], 2)
        self.assertTrue(any('処理設定JSON' in notice
                            for notice in manifest['notices']))

    def test_standalone_design_defaults_apply_to_legacy_route(self):
        shutil.copy(EXAMPLES / 'ribs_from_dat.csv',
                    self.root / 'ribs.csv')
        shutil.copy(EXAMPLES / 'naca3418.dat',
                    self.root / 'naca3418.dat')
        # Parameter CSV already sets the spar diameter; standalone design
        # changes the pipe hole, which the CSV does not specify.
        processing = self.write_json(
            'processing.json', dump_processing_settings(Processing(
                design=dict(pipe_enabled=False))))
        _, wings, errors, manifest = self.run_export(
            [self.root / 'ribs.csv', processing])
        self.assertEqual(errors, [])
        trace = manifest['pipe_hole_tracking'][0]
        self.assertEqual(trace['reason'], 'no_pipe_hole')

    def test_two_processing_inputs_are_ambiguous(self):
        shutil.copy(EXAMPLES / 'team_b' / 'ribs.csv',
                    self.root / 'ribs.csv')
        shutil.copy(EXAMPLES / 'team_b' / 'naca3418.dat',
                    self.root / 'naca3418.dat')
        first = self.write_json(
            'p1.json', dump_processing_settings(Processing(
                balsa=dict(plate_thickness_mm=5.0))))
        second = self.write_json(
            'p2.json', dump_processing_settings(Processing(
                balsa=dict(plate_thickness_mm=6.0))))
        _, wings, errors, manifest = self.run_export(
            [self.root / 'ribs.csv', first, second],
            balsa_settings=example_balsa(plate_thickness_mm=2.0))
        self.assertTrue(any(
            error['code'] == 'input_ambiguous_processing'
            for error in errors))
        # Neither is applied; GUI/CLI value stands.
        self.assertTrue(all(o['thickness_mm'] == 2.0 for o in wings[0]['outputs']
                            if o['kind'] in ('balsa', 'triangle')))


class SchemaDiagnosticTests(ExportCase):
    def document(self):
        return json.loads(
            (EXAMPLES / 'team_b' / 'conversion_request.json')
            .read_text())

    def test_unknown_version_and_kind(self):
        document = self.document()
        document['schema_version'] = 99
        with self.assertRaises(RequestError) as caught:
            parse_conversion_request(document)
        self.assertEqual(caught.exception.code,
                         'input_schema_unsupported')
        document = self.document()
        document['kind'] = 'something-else'
        self.assertFalse(is_conversion_request(document))
        self.assertFalse(is_processing_settings(document))

    def test_missing_identity_field_is_rib_diagnostic(self):
        document = self.document()
        del document['ribs'][0]['identity']['wing_id']
        items, diagnostics, _ = parse_conversion_request(document)
        self.assertEqual(items, [])
        self.assertEqual(diagnostics[0].code, 'input_missing_fields')
        self.assertEqual(diagnostics[0].scope, 'rib')

    def test_units_must_be_explicit(self):
        document = self.document()
        del document['ribs'][0]['airfoil']['units']
        items, diagnostics, _ = parse_conversion_request(document)
        self.assertEqual(items, [])
        self.assertEqual(diagnostics[0].code, 'input_invalid_value')

    def test_unknown_fields_rejected(self):
        document = self.document()
        document['ribs'][0]['surprise'] = 1
        items, diagnostics, _ = parse_conversion_request(document)
        self.assertEqual(items, [])
        self.assertEqual(diagnostics[0].code, 'input_unknown_fields')

    def test_display_name_never_infers_identity(self):
        document = self.document()
        document['ribs'][0]['identity']['display_name'] = 'Port Root'
        path = self.write_json('request.json', document)
        _, wings, errors, manifest = self.run_export([path])
        self.assertEqual(errors, [])
        self.assertEqual(self.hashes(wings), EXAMPLE_HASHES)
        self.assertEqual(
            {entry['wing'] for entry in manifest['nesting']},
            {'PANEL-Q'})

    def test_other_json_kinds_not_misread(self):
        # Settings / catalog / manifest shapes are not requests.
        for data in (
                {'secondary_structure': {}},
                {'schema_version': 1, 'units': 'cm', 'labels': {}},
                {'wings': [], 'counts': {}},
                {'schema_version': 1, 'units': 'cm', 'name': 'x'}):
            self.assertFalse(is_conversion_request(data))
            self.assertFalse(is_processing_settings(data))
        with self.assertRaises(RequestError):
            parse_processing_settings({'kind': 'wing-dxf-processing'
                                      '-settings',
                                      'schema_version': 1})

    def test_bad_request_file_reports_code_via_export(self):
        document = self.document()
        document['schema_version'] = 2
        path = self.write_json('request.json', document)
        destination, wings, errors = export_wings(
            [path], self.root / 'out',
            balsa_settings=example_balsa(), dat_settings=example_design())
        self.assertIsNone(destination)
        self.assertEqual(errors[0]['code'],
                         'input_schema_unsupported')
        self.assertEqual(errors[0]['scope'], 'input')


if __name__ == '__main__':
    unittest.main()
