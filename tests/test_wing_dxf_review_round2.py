"""Reproduction tests for the the review additional review (items 1-3).

Fictional teams/data only.  Each case was added before the fix;
unowned PC settings, short broken JSON and contradictory input
assignments must never generate with another team's values.
"""

import dataclasses
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from tests.example_settings import (EXAMPLES, dummy_settings,
                                    example_balsa, example_kwargs)
from wing_dxf.export import export_wings, read_entities

SAMPLE = Path(__file__).resolve().parents[1] / 'sample'


def measure(destination, wings):
    """(rib count, CNC thickness or None, TEXT counts by kind)."""
    if not wings:
        return 0, None, {}
    texts = {}
    for part in wings[0]['outputs']:
        entities = read_entities(
            (destination / part['path']).read_bytes())
        texts[part['kind']] = len(
            [e for e in entities if e['layer'] == 'TEXT'])
    cnc = next(p for p in wings[0]['outputs'] if p['kind'] == 'cnc')
    return len(wings), cnc['thickness_mm'], texts


class ReviewBbf72fdTests(unittest.TestCase):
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

    def unowned_options(self, **extra):
        settings = dataclasses.replace(
            dummy_settings(self.root, 7), cnc_thickness_mm=12.345)
        options = example_kwargs(balsa_settings=settings,
                                 settings_team=None)
        options.update(extra)
        return options

    def assignment(self, folder, names, team, filename='assignments.json'):
        files = [dict(path=name, sha256=hashlib.sha256(
            (folder / name).read_bytes()).hexdigest())
            for name in names]
        path = folder / filename
        path.write_text(json.dumps(dict(
            kind='wing-dxf-input-assignments', schema_version=1,
            team=team, files=files)), encoding='utf-8')
        return path

    # Item 1: unowned PC settings must not apply to explicit TeamID.
    def test_item1_unowned_pc_settings_rejected_for_explicit_team(self):
        destination, wings, errors = self.run_export(
            [self.csv], **self.unowned_options())
        self.assertIsNone(destination)
        self.assertEqual(measure(destination, wings), (0, None, {}))
        self.assertTrue(any(e['code'] == 'input_team_mismatch'
                            for e in errors), errors)

    def test_item1_unowned_catalog_never_opened(self):
        for catalog in (str(self.root / 'missing-catalog.json'),
                        str(self.root / 'broken-catalog.json')):
            if 'broken' in catalog:
                Path(catalog).write_text('{', encoding='utf-8')
            settings = dataclasses.replace(
                example_balsa(cnc_thickness_mm=12.345),
                label_catalog_path=catalog)
            destination, wings, errors = self.run_export(
                [self.csv],
                **example_kwargs(balsa_settings=settings,
                                 settings_team=None))
            self.assertIsNone(destination)
            self.assertEqual(wings, [])
            self.assertFalse(any(
                e['code'] == 'label_catalog_invalid' for e in errors),
                errors)
            self.assertTrue(any(
                e['code'] == 'input_team_mismatch' for e in errors),
                errors)

    def test_item1_self_contained_input_ignores_pc_state(self):
        # example.json carries complete embedded processing; a
        # broken unowned PC catalog / foreign thickness must not
        # affect it, and no PC label lines may appear.
        settings = dataclasses.replace(
            example_balsa(cnc_thickness_mm=12.345),
            label_catalog_path=str(self.root / 'missing.json'))
        destination, wings, errors = self.run_export(
            [EXAMPLES / 'example.json'],
            **example_kwargs(balsa_settings=settings,
                             settings_team=None))
        self.assertEqual(errors, [], errors)
        count, thickness, texts = measure(destination, wings)
        self.assertEqual(count, 1)
        self.assertNotEqual(thickness, 12.345)
        self.assertEqual(texts.get('balsa'), 0)
        self.assertEqual(texts.get('triangle'), 0)

    def test_item1_standalone_processing_without_team_ok(self):
        # Complete standalone processing (no team) is an independent
        # appropriate setting: explicit TeamID may use it, and the
        # unowned PC thickness/catalog must not leak in.
        processing = json.loads(self.rule.read_text(encoding='utf-8'))
        del processing['team']
        standalone = self.root / 'standalone.json'
        standalone.write_text(json.dumps(processing), encoding='utf-8')
        destination, wings, errors = self.run_export(
            [standalone, self.csv], **self.unowned_options())
        self.assertEqual(errors, [], errors)
        count, thickness, texts = measure(destination, wings)
        self.assertEqual((count, thickness), (1, 10.0))
        self.assertEqual(texts.get('balsa'), 0)
        self.assertEqual(texts.get('triangle'), 0)

    # Item 2: short broken JSON must not fall back to old settings.
    def test_item2_short_broken_json_stops(self):
        variants = [('', 'broken.json'), ('{', 'broken.json'),
                    ('{', 'data.json'), ('{', 'settings.json'),
                    ('{"kind": "wing-dxf-proc', 'anything.json'),
                    ('[', 'x.local.json')]
        for content, name in variants:
            for owner in (None, 'ORBIT'):
                broken = self.root / name
                broken.write_text(content, encoding='utf-8')
                options = self.unowned_options(settings_team=owner)
                destination, wings, errors = self.run_export(
                    [broken, self.csv], **options)
                self.assertIsNone(destination, (content, name, owner))
                self.assertEqual(wings, [])
                self.assertTrue(any(
                    e['code'] == 'input_processing_unreadable'
                    for e in errors), (content, name, owner, errors))

    def test_item2_invalid_processing_json_stops(self):
        # Parseable but invalid explicit processing settings: no
        # fallback to PC settings either.
        bad = self.root / 'bad-processing.json'
        bad.write_text(json.dumps(dict(
            kind='wing-dxf-processing-settings', schema_version=1,
            processing=dict(balsa=dict(cnc_thickness_mm='thick')))),
            encoding='utf-8')
        destination, wings, errors = self.run_export(
            [bad, self.csv], **self.unowned_options(
                settings_team='ORBIT'))
        self.assertIsNone(destination)
        self.assertEqual(wings, [])
        self.assertTrue(errors)

    def test_item2_shape_only_failure_keeps_partial_success(self):
        # A determinably shape-only failure (parseable master JSON
        # with broken geometry) keeps the existing partial success.
        from tests.test_wing_dxf_offline import SAMPLE as MASTER
        data = json.loads(MASTER.read_text(encoding='utf-8'))
        data['inner_outline']['segments'][0]['end'][0] += .01
        wrong = self.root / 'wrong-master.json'
        wrong.write_text(json.dumps(data), encoding='utf-8')
        destination, wings, errors = self.run_export(
            [wrong, self.rule, self.csv])
        self.assertEqual(len(wings), 1)
        self.assertTrue(errors)

    # Item 3: assignment team must agree with rule / explicit ID.
    def test_item3_assignment_team_contradicts_rule_and_csv(self):
        assignment = self.assignment(
            self.sample, ['ribs.csv', 'naca3418.dat'], 'ALPHA')
        destination, wings, errors = self.run_export(
            [self.rule, self.csv, assignment])
        self.assertIsNone(destination)
        self.assertEqual(measure(destination, wings), (0, None, {}))
        self.assertTrue(any(e['code'] == 'input_team_mismatch'
                            for e in errors), errors)

    def test_item3_assignment_agrees_but_csv_team_differs(self):
        folder = self.root / 'alpha-csv'
        shutil.copytree(SAMPLE, folder)
        (folder / 'ribs.csv').write_text(
            (folder / 'ribs.csv').read_text(encoding='utf-8').replace(
                ',ORBIT', ',ALPHA'), encoding='utf-8')
        assignment = self.assignment(
            folder, ['ribs.csv', 'naca3418.dat'], 'ORBIT')
        destination, wings, errors = self.run_export(
            [folder / 'ORBIT.json', folder / 'ribs.csv', assignment])
        self.assertIsNone(destination)
        self.assertEqual(wings, [])
        self.assertTrue(any(e['code'] == 'input_team_mismatch'
                            for e in errors), errors)

    def test_item3_assignment_contradicts_conversion_request(self):
        request = json.loads(
            (EXAMPLES / 'team_b' / 'conversion_request.json')
            .read_text(encoding='utf-8'))
        team = request['ribs'][0]['identity']['team']
        folder = self.root / 'request-case'
        folder.mkdir()
        path = folder / 'request.json'
        path.write_text(json.dumps(request), encoding='utf-8')
        assignment = self.assignment(folder, ['request.json'], 'ALPHA')
        self.assertNotEqual(team, 'ALPHA')
        destination, wings, errors = self.run_export(
            [path, assignment], **example_kwargs(settings_team=team))
        self.assertIsNone(destination)
        self.assertEqual(wings, [])
        self.assertTrue(any(e['code'] == 'input_team_mismatch'
                            for e in errors), errors)

    def test_item3_referenced_dat_other_team_rejected(self):
        first = self.assignment(self.sample, ['ribs.csv'], 'ORBIT',
                                'assign-orbit.json')
        second = self.assignment(self.sample, ['naca3418.dat'],
                                 'ALPHA', 'assign-alpha.json')
        destination, wings, errors = self.run_export(
            [self.rule, self.csv, first, second])
        self.assertIsNone(destination)
        self.assertEqual(wings, [])
        self.assertTrue(errors)

    def test_item3_same_file_two_assignments_rejected(self):
        first = self.assignment(
            self.sample, ['ribs.csv', 'naca3418.dat'], 'ORBIT',
            'assign-one.json')
        second = self.assignment(
            self.sample, ['ribs.csv', 'naca3418.dat'], 'ALPHA',
            'assign-two.json')
        destination, wings, errors = self.run_export(
            [self.rule, self.csv, first, second])
        self.assertIsNone(destination)
        self.assertEqual(wings, [])
        self.assertTrue(errors)

    def test_item3_consistent_assignment_keeps_dxf(self):
        baseline_dest, baseline, errors = self.run_export(
            [self.rule, self.csv])
        self.assertEqual(errors, [], errors)
        assignment = self.assignment(
            self.sample, ['ribs.csv', 'naca3418.dat'], 'ORBIT')
        destination, wings, errors = self.run_export(
            [self.rule, self.csv, assignment])
        self.assertEqual(errors, [], errors)
        self.assertEqual(
            {p['kind']: p['sha256'] for p in wings[0]['outputs']},
            {p['kind']: p['sha256'] for p in baseline[0]['outputs']})
        self.assertEqual(measure(destination, wings)[1], 10.0)


if __name__ == '__main__':
    unittest.main()
