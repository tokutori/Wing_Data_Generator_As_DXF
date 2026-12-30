"""Team isolation acceptance tests (P01-P06, T01-T09).

All teams, paths and values are fictional/synthetic.  Team B is the
bundled ORBIT sample; team A values are supplied only through the
PC-side settings arguments, exactly as a leftover local selection
would be.
"""

import dataclasses
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from tests.example_settings import (EXAMPLES, dummy_label, dummy_settings,
                                    example_balsa, example_design,
                                    example_kwargs, example_nesting)
from wing_dxf.export import export_wings, read_entities
from wing_dxf.settings import Settings, load_settings, save_settings

SAMPLE = Path(__file__).resolve().parents[1] / 'sample'


def write_catalog(folder, name, stroke):
    label = dummy_label(7)
    label['strokes'] = [stroke]
    path = Path(folder) / name
    path.write_text(json.dumps(dict(
        schema_version=1, units='cm', labels={'7': label})),
        encoding='utf-8')
    return path


def text_entities(destination, wing):
    result = {}
    for part in wing['outputs']:
        entities = read_entities((destination / part['path']).read_bytes())
        result[part['kind']] = [e for e in entities
                                if e['layer'] == 'TEXT']
    return result


def output_tree_text(destination):
    chunks = []
    for path in sorted(destination.rglob('*')):
        if path.is_file():
            chunks.append(path.relative_to(destination).as_posix())
            chunks.append(path.read_bytes().decode('utf-8', 'replace'))
    return '\n'.join(chunks)


class TeamIsolationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sample = self.root / 'sample'
        shutil.copytree(SAMPLE, self.sample)
        # B input carries explicit TeamID=ORBIT (bundled sample).
        csv_path = self.sample / 'ribs.csv'
        self.rule = self.sample / 'ORBIT.json'
        self.csv = csv_path
        self.counter = 0

    def run_export(self, inputs, **options):
        self.counter += 1
        destination, wings, errors = export_wings(
            inputs, self.root / f'out{self.counter}', **options)
        manifest = (json.loads((destination / 'manifest.json')
                                .read_text(encoding='utf-8'))
                    if destination else None)
        return destination, wings, errors, manifest

    def leftover_a(self):
        """PC settings of fictional team A: catalog + unused thickness."""
        settings = dummy_settings(self.root, 7)
        return dataclasses.replace(settings, cnc_thickness_mm=12.345)

    # T01/T02: leftover A catalog/thickness must not reach B.
    def test_t01_t02_leftover_catalog_and_thickness_isolated(self):
        for options in (dict(balsa_settings=self.leftover_a()),
                        dict(balsa_settings=self.leftover_a(),
                             settings_team='ALPHA')):
            destination, wings, errors, manifest = self.run_export(
                [self.rule, self.csv], **options)
            self.assertEqual(errors, [], errors)
            texts = text_entities(destination, wings[0])
            self.assertEqual(texts['balsa'], [])
            self.assertEqual(texts['triangle'], [])
            cnc = next(p for p in wings[0]['outputs']
                       if p['kind'] == 'cnc')
            self.assertEqual(cnc['thickness_mm'], 10.0)
            self.assertFalse('12.345' in output_tree_text(destination),
                             '12.345 found in output tree')
            self.assertNotIn('settings', manifest)

    # T01 counterpart: same-team explicit registration is honoured.
    def test_t01_same_team_catalog_registration(self):
        catalog = write_catalog(
            self.root, 'orbit-catalog.json',
            [[0., 0., 0.], [.17, .09, 0.]])
        destination, wings, errors, _ = self.run_export(
            [self.rule, self.csv],
            label_catalogs={'ORBIT': str(catalog)})
        self.assertEqual(errors, [], errors)
        texts = text_entities(destination, wings[0])
        self.assertEqual(len(texts['balsa']), 1)
        self.assertEqual(len(texts['triangle']), 1)
        self.assertEqual(texts['cnc'], [])

    # T03: rejected other-team input leaves no trace in shared output.
    def test_t03_rejected_input_not_in_shared_output(self):
        secret_dir = self.root / 'ZZSECRETPARENT'
        secret_dir.mkdir()
        shutil.copy(self.sample / 'naca3418.dat',
                    secret_dir / 'naca3418.dat')
        other = secret_dir / 'ZZSECRETFILE.csv'
        other.write_text(
            'WingID,Station,DisplayName,MarkKey,AirfoilFile,'
            'Chord_mm,SparDiameter_mm,TeamID\n'
            'PANEL-X,ST-01,ZZSECRETNAME,7,naca3418.dat,540,38,OTHER\n',
            encoding='utf-8')
        destination, wings, errors, manifest = self.run_export(
            [self.rule, self.csv, other],
            balsa_settings=self.leftover_a())
        self.assertEqual(len(wings), 1)
        self.assertTrue(errors)  # local detail still reported
        tree = output_tree_text(destination)
        for token in ('ZZSECRETPARENT', 'ZZSECRETFILE', 'ZZSECRETNAME',
                      'OTHER', str(secret_dir)):
            self.assertFalse(token in tree, f'{token!r} found in output tree')
        for entry in manifest['errors']:
            self.assertIn('code', entry)
            self.assertIn('input_index', entry)
            self.assertNotIn('input', entry)
        # All-mismatch: no output at all.
        destination, wings, errors, _ = self.run_export(
            [self.rule, other])
        self.assertIsNone(destination)
        self.assertEqual(wings, [])

    # T04/T05: A->B->A, same MarkKey different strokes, broken A.
    def test_t04_t05_catalogs_are_per_team(self):
        orbit = write_catalog(self.root, 'orbit.json',
                              [[0., 0., 0.], [.17, .09, 0.]])
        alpha = write_catalog(self.root, 'alpha.json',
                              [[0., 0., 0.], [.05, .20, 0.]])
        registry = {'ORBIT': str(orbit), 'ALPHA': str(alpha)}
        dest_b, wings_b, errors, _ = self.run_export(
            [self.rule, self.csv], label_catalogs=registry)
        self.assertEqual(errors, [], errors)
        texts_b = text_entities(dest_b, wings_b[0])['balsa']
        self.assertEqual(len(texts_b), 1)
        # Breaking/removing A's catalog must not change B at all.
        alpha.write_text('{broken', encoding='utf-8')
        dest_b2, wings_b2, errors, _ = self.run_export(
            [self.rule, self.csv], label_catalogs=registry)
        self.assertEqual(errors, [], errors)
        self.assertEqual(
            {p['kind']: p['sha256'] for p in wings_b[0]['outputs']},
            {p['kind']: p['sha256'] for p in wings_b2[0]['outputs']})
        # A different registered stroke gives different coordinates.
        registry['ORBIT'] = str(write_catalog(
            self.root, 'orbit2.json', [[0., 0., 0.], [.05, .20, 0.]]))
        dest_b3, wings_b3, errors, _ = self.run_export(
            [self.rule, self.csv], label_catalogs=registry)
        self.assertEqual(errors, [], errors)
        texts_b3 = text_entities(dest_b3, wings_b3[0])['balsa']
        self.assertNotEqual(
            [(e.get('start'), e.get('end')) for e in texts_b],
            [(e.get('start'), e.get('end')) for e in texts_b3])

    def test_t05_registered_but_missing_catalog_stops(self):
        destination, wings, errors, _ = self.run_export(
            [self.rule, self.csv],
            label_catalogs={'ORBIT': str(self.root / 'missing.json')})
        self.assertIsNone(destination)
        self.assertTrue(any(e['code'] == 'label_catalog_invalid'
                            for e in errors), errors)

    # T06: missing/blank/case-different identity, embedded path,
    # legacy mixing, stale assignment.
    def test_t06_identity_required_in_team_mode(self):
        plain = self.root / 'plain'
        shutil.copytree(SAMPLE, plain)
        lines = (plain / 'ribs.csv').read_text(
            encoding='utf-8').splitlines()
        (plain / 'ribs.csv').write_text(
            '\n'.join(line.rsplit(',', 1)[0] for line in lines)
            + '\n', encoding='utf-8')  # TeamID column removed
        destination, wings, errors, _ = self.run_export(
            [plain / 'ORBIT.json', plain / 'ribs.csv'])
        self.assertIsNone(destination)
        self.assertTrue(any(e['code'] == 'input_team_unassigned'
                            for e in errors), errors)
        # Case difference is a mismatch, blank is unassigned.
        for team_id, code in (('orbit', 'input_team_mismatch'),
                              ('', 'input_team_unassigned')):
            folder = self.root / f'case{team_id or "blank"}'
            shutil.copytree(SAMPLE, folder)
            csv_path = folder / 'ribs.csv'
            lines = csv_path.read_text(encoding='utf-8').splitlines()
            lines[1] = lines[1].rsplit(',', 1)[0] + ',' + team_id
            csv_path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
            destination, wings, errors, _ = self.run_export(
                [folder / 'ORBIT.json', csv_path])
            self.assertIsNone(destination, team_id)
            self.assertTrue(any(e['code'] == code for e in errors),
                            (team_id, errors))

    def test_t06_assignment_file_assigns_idless_input(self):
        folder = self.root / 'assigned'
        shutil.copytree(SAMPLE, folder)
        lines = (folder / 'ribs.csv').read_text(
            encoding='utf-8').splitlines()
        (folder / 'ribs.csv').write_text(
            '\n'.join(line.rsplit(',', 1)[0] for line in lines)
            + '\n', encoding='utf-8')
        assignment = folder / 'assignments.json'
        assignment.write_text(json.dumps(dict(
            kind='wing-dxf-input-assignments', schema_version=1,
            team='ORBIT',
            files=[dict(path=name, sha256=hashlib.sha256(
                (folder / name).read_bytes()).hexdigest())
                for name in ('ribs.csv', 'naca3418.dat')])),
            encoding='utf-8')
        destination, wings, errors, _ = self.run_export(
            [folder / 'ORBIT.json', folder / 'ribs.csv', assignment])
        self.assertEqual(errors, [], errors)
        self.assertEqual(len(wings), 1)
        # Changed input invalidates the old assignment.
        with (folder / 'ribs.csv').open('a', encoding='utf-8') as fh:
            fh.write('\n')
        destination, wings, errors, _ = self.run_export(
            [folder / 'ORBIT.json', folder / 'ribs.csv', assignment])
        self.assertIsNone(destination)
        self.assertTrue(any(e['code'] in (
            'input_team_unassigned', 'input_assignment_stale')
            for e in errors), errors)

    def test_t06_embedded_catalog_path_rejected(self):
        request = json.loads(
            (EXAMPLES / 'team_b' / 'conversion_request.json')
            .read_text(encoding='utf-8'))
        request['processing']['balsa']['label_catalog_path'] = \
            'ZZSECRET/catalog.json'
        path = self.root / 'request.json'
        path.write_text(json.dumps(request), encoding='utf-8')
        destination, wings, errors, _ = self.run_export(
            [path], **example_kwargs())
        self.assertIsNone(destination)
        self.assertTrue(any(
            e['code'] == 'input_label_catalog_path_forbidden'
            for e in errors), errors)

    def test_t06_legacy_settings_do_not_fill_team_rule(self):
        # Rule with a dimension removed must stop even though the PC
        # settings carry a value for it.
        rule = json.loads(self.rule.read_text(encoding='utf-8'))
        del rule['processing']['balsa']['cnc_thickness_mm']
        broken = self.root / 'broken-rule.json'
        broken.write_text(json.dumps(rule), encoding='utf-8')
        destination, wings, errors, _ = self.run_export(
            [broken, self.csv], balsa_settings=example_balsa(),
            dat_settings=example_design(),
            nesting_settings=example_nesting())
        self.assertIsNone(destination)
        self.assertTrue(errors)

    # T07: varying A-side PC values never changes B output bytes.
    def test_t07_b_output_invariant_to_a_settings(self):
        baseline = None
        variants = [
            {},
            dict(balsa_settings=self.leftover_a()),
            dict(balsa_settings=example_balsa(cnc_thickness_mm=3.0,
                                              plate_thickness_mm=9.0),
                 dat_settings=example_design(spar_diameter_mm=20.0),
                 nesting_settings=example_nesting(board_width_mm=99.0)),
            dict(label_catalogs={'ALPHA': str(write_catalog(
                self.root, 'a.json', [[0., 0., 0.], [.17, .09, 0.]]))}),
        ]
        for options in variants:
            destination, wings, errors, manifest = self.run_export(
                [self.rule, self.csv], **options)
            self.assertEqual(errors, [], errors)
            snapshot = (
                sorted(p.relative_to(destination).as_posix()
                       for p in destination.rglob('*') if p.is_file()),
                {p['kind']: p['sha256'] for p in wings[0]['outputs']},
                manifest['counts'])
            if baseline is None:
                baseline = snapshot
            self.assertEqual(snapshot, baseline)

    # T08: fake absolute paths of several forms stay out of output.
    def test_t08_fake_paths_not_in_output_tree(self):
        other = self.root / 'other.csv'
        other.write_text(
            'WingID,Station,DisplayName,MarkKey,AirfoilFile,'
            'Chord_mm,SparDiameter_mm,TeamID\n'
            'P,S,ZZNAME,7,/ZZUNIX/ZZFILE.dat,540,38,OTHER\n'
            'P,S,ZZNAME2,7,C:\\\\ZZWIN\\\\ZZFILE.dat,540,38,OTHER\n'
            'P,S,ZZNAME3,7,\\\\\\\\ZZUNC\\\\ZZSHARE\\\\ZZFILE.dat,'
            '540,38,OTHER\n',
            encoding='utf-8')
        destination, wings, errors, manifest = self.run_export(
            [self.rule, self.csv, other])
        self.assertEqual(len(wings), 1)
        tree = output_tree_text(destination)
        for token in ('ZZUNIX', 'ZZWIN', 'ZZUNC', 'ZZSHARE', 'ZZNAME',
                      'OTHER'):
            self.assertFalse(token in tree, f'{token!r} found in output tree')
        json.loads((destination / 'manifest.json')
                   .read_text(encoding='utf-8'))

    # T09: legitimate same-team input keeps geometry (hashes of the
    # bundled synthetic example route are covered elsewhere; here
    # the sample with explicit TeamID equals the assigned route).
    def test_t09_explicit_and_assigned_routes_match(self):
        dest1, wings1, errors1, _ = self.run_export(
            [self.rule, self.csv])
        self.assertEqual(errors1, [], errors1)
        folder = self.root / 'assigned2'
        shutil.copytree(SAMPLE, folder)
        lines = (folder / 'ribs.csv').read_text(
            encoding='utf-8').splitlines()
        (folder / 'ribs.csv').write_text(
            '\n'.join(line.rsplit(',', 1)[0] for line in lines)
            + '\n', encoding='utf-8')
        assignment = folder / 'assignments.json'
        assignment.write_text(json.dumps(dict(
            kind='wing-dxf-input-assignments', schema_version=1,
            team='ORBIT',
            files=[dict(path=name, sha256=hashlib.sha256(
                (folder / name).read_bytes()).hexdigest())
                for name in ('ribs.csv', 'naca3418.dat')])),
            encoding='utf-8')
        dest2, wings2, errors2, _ = self.run_export(
            [folder / 'ORBIT.json', folder / 'ribs.csv', assignment])
        self.assertEqual(errors2, [], errors2)
        self.assertEqual(
            {p['kind']: p['sha256'] for p in wings1[0]['outputs']},
            {p['kind']: p['sha256'] for p in wings2[0]['outputs']})

    # P05: PC settings carry an owner team and per-team catalogs;
    # legacy files load unowned and are preserved on migration.
    def test_settings_owner_and_catalog_registry_round_trip(self):
        path = self.root / 'settings.json'
        settings = Settings(
            balsa=example_balsa(), dat_master=example_design(),
            nesting=example_nesting(), team_id='ALPHA',
            label_catalogs={'ALPHA': 'a-catalog.json',
                            'ORBIT': 'o-catalog.json'})
        save_settings(path, settings)
        loaded = load_settings(path)
        self.assertEqual(loaded.team_id, 'ALPHA')
        # Relative registry paths resolve against the settings
        # file's folder, like the legacy catalog selection.
        self.assertEqual(Path(loaded.label_catalogs['ORBIT']).name,
                         'o-catalog.json')
        legacy = self.root / 'legacy-settings.json'
        legacy.write_text(json.dumps(dict(schema_version=1)),
                          encoding='utf-8')
        self.assertIsNone(load_settings(legacy).team_id)
        self.assertEqual(load_settings(legacy).label_catalogs, {})


if __name__ == '__main__':
    unittest.main()
