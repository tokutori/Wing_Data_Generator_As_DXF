"""Issue #104: input separation (core / adapters / team example)."""

import builtins
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from wing_dxf import core
from wing_dxf.adapters import is_team_csv, read_team_csv
from wing_dxf.balsa_settings import BalsaSettings
from wing_dxf.dat_geometry import parse_dat
from wing_dxf.dat_master import DatMasterSettings
from wing_dxf.export import export_wings
from wing_dxf.nesting import NestingSettings

from tests.example_settings import (
    example_balsa, example_design, example_kwargs, example_nesting)

EXAMPLES = Path(__file__).resolve().parents[1] / 'wing_dxf' / 'examples'
TEAM_HEADER = ('WingID,Station,DisplayName,MarkKey,AirfoilFile,'
               'Chord_mm,SparDiameter_mm\n')


def team_request(display='ORBIT-PANEL-Q-07', wing_id='PANEL-Q'):
    points = parse_dat((EXAMPLES / 'naca3418.dat').read_text())
    strokes = tuple(BalsaSettings().strokes_for(7, 0.))
    return core.RibRequest(
        core.Identity('ORBIT', wing_id, 'ST-07', display, '7'),
        core.SourceRef('ribs.csv', 2,
                       nesting_scope=f'ORBIT/{wing_id}'),
        'airfoil', airfoil=points,
        design=example_design(spar_diameter_mm=38),
        chord_mm=540, label_strokes=strokes)


class CoreInMemoryTests(unittest.TestCase):
    def test_no_file_gui_or_settings_access(self):
        """入力手段を外すテスト: core runs on memory values only."""
        request = team_request()
        options = core.ExecutionOptions(balsa=example_balsa(),
                                        nesting=example_nesting())

        def forbidden(*args, **kwargs):
            raise AssertionError('core must not touch files or GUI')

        with mock.patch.object(builtins, 'open', forbidden), \
                mock.patch.object(Path, 'read_bytes', forbidden), \
                mock.patch.object(Path, 'read_text', forbidden), \
                mock.patch.object(Path, 'open', forbidden), \
                mock.patch.dict('sys.modules', {'tkinter': None}):
            results = core.convert_ribs([request], options)
            sheets, held = core.plan_nesting(results, example_nesting(), example_balsa())
        self.assertTrue(results[0].ok, results[0].diagnostics)
        self.assertEqual(held, {})
        self.assertEqual(len(sheets), 2)

    def test_same_design_same_bytes_regardless_of_display_name(self):
        first = core.convert_rib(
            team_request(), core.ExecutionOptions(balsa=example_balsa()))
        renamed = core.convert_rib(
            team_request(display='Port Root'),
            core.ExecutionOptions(balsa=example_balsa()))
        self.assertTrue(first.ok and renamed.ok)
        self.assertEqual(first.dxf, renamed.dxf)
        self.assertEqual(
            [part.outline for part in first.parts],
            [part.outline for part in renamed.parts])

    def test_explicit_identity_master_name_not_parsed(self):
        """name=ORBIT-PANEL-Q-07 works when identity/strokes are explicit."""
        data = json.loads(
            (EXAMPLES / 'sample-rib-07.json').read_text())
        data['name'] = 'ORBIT-PANEL-Q-07'
        strokes = tuple(BalsaSettings().strokes_for(7, 0.))
        request = core.RibRequest(
            core.Identity('ORBIT', 'PANEL-Q', 'ST-07', 'ORBIT-PANEL-Q-07',
                          '7'),
            core.SourceRef('master.json'), 'master', master=data,
            label_strokes=strokes)
        result = core.convert_rib(
            request, core.ExecutionOptions(balsa=example_balsa()))
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(len(result.dxf), 3)


class TeamAdapterTests(unittest.TestCase):
    def run_team(self, rows, header=TEAM_HEADER):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        shutil.copy(EXAMPLES / 'naca3418.dat',
                    Path(folder) / 'naca3418.dat')
        path = Path(folder) / 'ribs.csv'
        path.write_text(header + rows, encoding='utf-8')
        destination, wings, errors = export_wings(
            [path], Path(folder) / 'out',
            **example_kwargs())
        manifest = (json.loads((destination / 'manifest.json')
                                .read_text())
                    if destination else None)
        return destination, wings, errors, manifest

    def test_bundled_example_matches_example_geometry(self):
        payload = (EXAMPLES / 'team_b' / 'ribs.csv').read_bytes()
        self.assertTrue(is_team_csv(payload))
        _, team_wings, team_errors, team_manifest = self.run_team(
            'PANEL-Q,ST-07,ORBIT-PANEL-Q-07,7,naca3418.dat,540,38\n')
        self.assertEqual(team_errors, [])
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        _, legacy_wings, legacy_errors = export_wings(
            [EXAMPLES / 'ribs_from_dat.csv'], Path(folder) / 'out',
            **example_kwargs())
        self.assertEqual(legacy_errors, [])
        self.assertEqual(
            {o['kind']: o['sha256'] for o in team_wings[0]['outputs']},
            {o['kind']: o['sha256']
             for o in legacy_wings[0]['outputs']})
        self.assertEqual(team_wings[0]['identity']['wing_id'], 'PANEL-Q')
        self.assertEqual(team_manifest['counts']['total_dxf'], 6)

    def test_display_name_change_keeps_geometry_and_grouping(self):
        _, wings, errors, manifest = self.run_team(
            'PANEL-Q,ST-07,Port Root,7,naca3418.dat,540,38\n')
        self.assertEqual(errors, [])
        _, reference, reference_errors, _ = self.run_team(
            'PANEL-Q,ST-07,ORBIT-PANEL-Q-07,7,naca3418.dat,540,38\n')
        self.assertEqual(reference_errors, [])
        self.assertEqual(
            {o['kind']: o['sha256'] for o in wings[0]['outputs']},
            {o['kind']: o['sha256'] for o in reference[0]['outputs']})
        self.assertEqual(
            {entry['wing'] for entry in manifest['nesting']}, {'PANEL-Q'})

    def test_same_rib_id_on_other_wing_nests_separately(self):
        _, wings, errors, manifest = self.run_team(
            'PANEL-Q,ST-07,ORBIT-PANEL-Q-07,7,naca3418.dat,540,38\n'
            'PANEL-Z,ST-07,ORBIT-PANEL-Q-07,7,naca3418.dat,540,38\n')
        self.assertEqual(errors, [])
        self.assertEqual(len(wings), 2)
        self.assertEqual(
            {entry['wing'] for entry in manifest['nesting']},
            {'PANEL-Q', 'PANEL-Z'})
        self.assertEqual(manifest['counts']['nesting_dxf'], 4)

    def test_missing_unit_column_is_diagnosed_by_code(self):
        header = TEAM_HEADER.replace('Chord_mm', 'Chord')
        destination, wings, errors, manifest = self.run_team(
            'PANEL-Q,ST-07,ORBIT-PANEL-Q-07,7,naca3418.dat,540,38\n',
            header=header)
        # Header no longer matches the adapter, so it falls through
        # to the legacy readers and fails there; the adapter itself
        # reports the missing column with a code.
        requests, diagnostics = read_team_csv(
            Path('ribs.csv'),
            (header + 'PANEL-Q,ST-07,X,7,naca3418.dat,540,38\n')
            .encode())
        self.assertEqual(requests, [])
        self.assertEqual(diagnostics[0].code, 'input_missing_columns')
        self.assertEqual(diagnostics[0].scope, 'input')

    def test_missing_mark_strokes_label_less_with_notice(self):
        _, wings, errors, manifest = self.run_team(
            'PANEL-Q,ST-07,ORBIT-PANEL-Q-07,99,naca3418.dat,540,38\n')
        self.assertEqual(errors, [])
        self.assertEqual(len(wings), 1)
        support = next(o for o in wings[0]['outputs']
                       if o['kind'] == 'balsa')
        self.assertEqual(support['marking_strokes'], 0)
        self.assertTrue(any('文字なし' in notice
                            for notice in manifest['notices']))

    def test_errors_carry_code_and_scope(self):
        _, _, errors, manifest = self.run_team(
            'PANEL-Q,ST-07,ORBIT-PANEL-Q-07,7,missing.dat,540,38\n'
            'PANEL-Q,ST-08,ORBIT-PANEL-Q-08,7,naca3418.dat,540,38\n')
        self.assertTrue(errors)
        for error in manifest['errors']:
            self.assertIn('code', error)
            self.assertIn('scope', error)
        self.assertEqual(errors[0]['code'], 'input_row_invalid')
        self.assertEqual(errors[0]['scope'], 'rib')


if __name__ == '__main__':
    unittest.main()
