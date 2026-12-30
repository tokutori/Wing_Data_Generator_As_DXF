"""Reproduction tests for the the review review (items 1-5).

Fictional teams/data only.  Each case was added before the fix and
failed; after the fix the other team's settings never generate.
"""

import dataclasses
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from tests.example_settings import (dummy_settings, example_balsa,
                                    example_kwargs)
from wing_dxf.__main__ import main as cli_main
from wing_dxf.export import export_wings, read_entities
from wing_dxf.settings import inputs_with_registered_default

SAMPLE = Path(__file__).resolve().parents[1] / 'sample'


def tree_text(destination):
    chunks = []
    for path in sorted(Path(destination).rglob('*')):
        if path.is_file():
            chunks.append(path.relative_to(destination).as_posix())
            chunks.append(path.read_bytes().decode('utf-8', 'replace'))
    return '\n'.join(chunks)


def assert_absent(case, destination, tokens):
    """Full-tree search; only the failure message is shortened."""
    tree = tree_text(destination)
    for token in tokens:
        case.assertFalse(token in tree,
                         f'{token!r} found in output tree')


class ReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sample = self.root / 'sample'
        shutil.copytree(SAMPLE, self.sample)
        self.rule = self.sample / 'ORBIT.json'
        self.csv = self.sample / 'ribs.csv'
        self.counter = 0

    def run_export(self, inputs, **options):
        self.counter += 1
        destination, wings, errors = export_wings(
            inputs, self.root / f'out{self.counter}', **options)
        return destination, wings, errors

    def alpha_options(self):
        catalog = dummy_settings(self.root, 7).label_catalog_path
        return example_kwargs(
            balsa_settings=example_balsa(cnc_thickness_mm=12.345),
            settings_team='ALPHA',
            label_catalogs={'ALPHA': catalog})

    # Item 1: no rule / broken rule must not adopt ALPHA settings.
    def test_item1_no_rule_team_mismatch_rejected(self):
        destination, wings, errors = self.run_export(
            [self.csv], **self.alpha_options())
        self.assertIsNone(destination)
        self.assertEqual(wings, [])
        self.assertTrue(any(e['code'] == 'input_team_mismatch'
                            for e in errors), errors)

    def test_item1_broken_rule_stops_everything(self):
        broken = self.root / 'broken.json'
        broken.write_text(
            self.rule.read_text(encoding='utf-8')[:50],
            encoding='utf-8')
        destination, wings, errors = self.run_export(
            [broken, self.csv], **self.alpha_options())
        self.assertIsNone(destination)
        self.assertEqual(wings, [])
        self.assertTrue(errors)

    def test_item1_mixed_csv_partial_success_keeps_own_team(self):
        # ORBIT row + ALPHA row, settings owned by ORBIT: only the
        # ORBIT rib generates, with ORBIT (rule-less PC) values.
        lines = self.csv.read_text(encoding='utf-8').splitlines()
        mixed = self.sample / 'mixed.csv'
        mixed.write_text(
            '\n'.join([lines[0], lines[1],
                       lines[1].rsplit(',', 1)[0] + ',ALPHA']) + '\n',
            encoding='utf-8')
        destination, wings, errors = self.run_export(
            [mixed], **example_kwargs(settings_team='ORBIT'))
        self.assertEqual(len(wings), 1)
        self.assertTrue(any(e['code'] == 'input_team_mismatch'
                            for e in errors), errors)

    def test_item1_conversion_request_team_mismatch(self):
        from tests.example_settings import EXAMPLES
        request = json.loads(
            (EXAMPLES / 'team_b' / 'conversion_request.json')
            .read_text(encoding='utf-8'))
        team = request['ribs'][0]['identity']['team']
        # Without embedded processing the request is not
        # self-contained, so another team's PC settings refuse.
        # (A complete embedded processing generates independently
        # of PC state; see test_wing_dxf_review_round2.)
        del request['processing']
        path = self.root / 'request.json'
        path.write_text(json.dumps(request), encoding='utf-8')
        destination, wings, errors = self.run_export(
            [path], **example_kwargs(settings_team='ALPHA'))
        self.assertIsNone(destination, team)
        self.assertTrue(any(e['code'] == 'input_team_mismatch'
                            for e in errors), errors)

    def test_item1_registered_default_missing_stops(self):
        inputs = inputs_with_registered_default(
            [self.csv], str(self.root / 'missing-rule.json'))
        # Missing registered default must surface, not silently
        # fall back to PC settings of another team.
        destination, wings, errors = self.run_export(
            inputs, **self.alpha_options())
        self.assertIsNone(destination)
        self.assertTrue(errors)

    # Item 2: assignment must cover referenced DAT; stale excludes.
    def _assignment(self, folder, names, team='ORBIT'):
        files = [dict(path=name, sha256=hashlib.sha256(
            (folder / name).read_bytes()).hexdigest())
            for name in names]
        path = folder / 'assignments.json'
        path.write_text(json.dumps(dict(
            kind='wing-dxf-input-assignments', schema_version=1,
            team=team, files=files)), encoding='utf-8')
        return path

    def test_item2_stale_dat_excludes_rib(self):
        assignment = self._assignment(
            self.sample, ['ribs.csv', 'naca3418.dat'])
        dat = self.sample / 'naca3418.dat'
        dat.write_text(dat.read_text(encoding='utf-8').replace(
            '0.001096', '0.001097'), encoding='utf-8')
        destination, wings, errors = self.run_export(
            [self.rule, self.csv, assignment])
        self.assertIsNone(destination)
        self.assertEqual(wings, [])
        self.assertTrue(any(e['code'] == 'input_assignment_stale'
                            for e in errors), errors)

    def test_item2_assignment_without_dat_rejected(self):
        folder = self.root / 'assigned'
        shutil.copytree(SAMPLE, folder)
        lines = (folder / 'ribs.csv').read_text(
            encoding='utf-8').splitlines()
        (folder / 'ribs.csv').write_text(
            '\n'.join(line.rsplit(',', 1)[0] for line in lines)
            + '\n', encoding='utf-8')
        assignment = self._assignment(folder, ['ribs.csv'])
        destination, wings, errors = self.run_export(
            [folder / 'ORBIT.json', folder / 'ribs.csv', assignment])
        self.assertIsNone(destination)
        self.assertTrue(errors)

    def test_item2_assignment_with_dat_ok(self):
        folder = self.root / 'assigned-ok'
        shutil.copytree(SAMPLE, folder)
        lines = (folder / 'ribs.csv').read_text(
            encoding='utf-8').splitlines()
        (folder / 'ribs.csv').write_text(
            '\n'.join(line.rsplit(',', 1)[0] for line in lines)
            + '\n', encoding='utf-8')
        assignment = self._assignment(
            folder, ['ribs.csv', 'naca3418.dat'])
        destination, wings, errors = self.run_export(
            [folder / 'ORBIT.json', folder / 'ribs.csv', assignment])
        self.assertEqual(errors, [], errors)
        self.assertEqual(len(wings), 1)

    # Item 3: local diagnostics must not land in shared output.
    def test_item3_diagnostics_inside_output_refused(self):
        other = self.root / 'other.csv'
        other.write_text(
            self.csv.read_text(encoding='utf-8').replace(
                'ORBIT', 'OTHER'), encoding='utf-8')
        out = self.root / 'out'
        code = cli_main([str(self.rule), str(self.csv), str(other),
                         '-o', str(out),
                         '--local-diagnostics',
                         str(out / 'diagnostics.json')])
        self.assertEqual(code, 1)
        self.assertFalse(out.exists())

    def test_item3_diagnostics_outside_output_ok(self):
        out = self.root / 'out2'
        diag = self.root / 'diagnostics.json'
        code = cli_main([str(self.rule), str(self.csv),
                         '-o', str(out),
                         '--local-diagnostics', str(diag)])
        self.assertEqual(code, 0)
        self.assertTrue((out / 'manifest.json').is_file())
        self.assertTrue(diag.is_file())

    def test_item3_diagnostics_symlink_into_output_refused(self):
        out = self.root / 'out3'
        out.mkdir()
        link = self.root / 'link'
        link.symlink_to(out, target_is_directory=True)
        code = cli_main([str(self.rule), str(self.csv),
                         '-o', str(out),
                         '--local-diagnostics',
                         str(link / 'diagnostics.json')])
        self.assertEqual(code, 1)
        self.assertFalse((out / 'diagnostics.json').exists())
        self.assertFalse((out / 'manifest.json').exists())

    # Item 4: owner switch reloads catalog, never re-registers old.
    def test_item4_owner_switch_catalog_resolution(self):
        from wing_dxf.gui_settings import catalog_for_owner
        catalogs = {'ALPHA': 'alpha.json', 'ORBIT': 'orbit.json'}
        self.assertEqual(
            catalog_for_owner('ORBIT', catalogs, 'alpha.json',
                              'ALPHA'), 'orbit.json')
        self.assertEqual(
            catalog_for_owner('BETA', catalogs, 'alpha.json',
                              'ALPHA'), '')
        self.assertEqual(
            catalog_for_owner('ALPHA', catalogs, 'alpha.json',
                              'ALPHA'), 'alpha.json')
        self.assertEqual(
            catalog_for_owner('', catalogs, 'alpha.json',
                              'ALPHA'), '')

    # Item 5: full-tree search finds tail identifiers.
    def test_item5_tail_identifier_detected(self):
        folder = self.root / 'tree'
        folder.mkdir()
        (folder / 'big.txt').write_text(
            'x' * 5000 + 'ZZTAILTOKEN', encoding='utf-8')
        with self.assertRaises(AssertionError):
            assert_absent(self, folder, ['ZZTAILTOKEN'])


if __name__ == '__main__':
    unittest.main()
