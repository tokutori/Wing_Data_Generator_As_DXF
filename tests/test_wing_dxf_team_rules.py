import json
import shutil
from pathlib import Path
import tempfile
import unittest

from tests.example_settings import EXAMPLES, example_balsa, example_design, example_nesting
from wing_dxf.adapters import parse_processing_settings
from wing_dxf.export import export_wings, read_entities
from tests.example_settings import dummy_settings
from wing_dxf.settings import Settings, save_team_rules


class TeamRulesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / 'team.local.json'
        # Team-rule runs require explicit identity: copy the
        # synthetic CSV and add a TeamID column for ALPHA.
        shutil.copy(EXAMPLES / 'team_b' / 'naca3418.dat',
                    self.root / 'naca3418.dat')
        lines = (EXAMPLES / 'team_b' / 'ribs.csv').read_text(
            encoding='utf8').splitlines()
        lines[0] += ',TeamID'
        lines[1] += ',ALPHA'
        self.csv = self.root / 'ribs.csv'
        self.csv.write_text('\n'.join(lines) + '\n', encoding='utf8')
        self.settings = Settings(
            balsa=example_balsa(cnc_thickness_mm=12.5),
            dat_master=example_design(), nesting=example_nesting(),
            sketch={'dat': {'private': True}})
        save_team_rules(self.path, self.settings, ' ALPHA ')

    def run_rules(self, *inputs):
        return export_wings([self.path, *inputs], self.root / 'result')

    def test_portable_rule_round_trip_and_team_csv(self):
        data = json.loads(self.path.read_text(encoding='utf8'))
        self.assertEqual(data['team'], 'ALPHA')
        self.assertEqual(set(data['processing']), {'design', 'balsa', 'nesting'})
        self.assertNotIn('private', str(data))
        self.assertEqual(parse_processing_settings(data).team, 'ALPHA')
        dest, wings, errors = self.run_rules(self.csv)
        self.assertFalse(errors, errors)
        self.assertEqual(wings[0]['identity']['team'], 'ALPHA')
        cnc, = [part for part in wings[0]['outputs'] if part['kind'] == 'cnc']
        self.assertEqual(cnc['thickness_mm'], 12.5)
        manifest = json.loads((dest / 'manifest.json').read_bytes())
        self.assertEqual(manifest['processing_settings_inputs'][0]['team'], 'ALPHA')

    def test_marks_require_same_team_registration(self):
        # Split of the former inheritance test: an unowned PC
        # catalog selection and another team's registration are
        # never inherited by a team-rule run.
        leftover = dummy_settings(self.root, 7)
        catalog = leftover.label_catalog_path
        cases = [
            ('none', {}, False),
            ('unowned-pc-selection',
             dict(balsa_settings=leftover), False),
            ('other-team-registration',
             dict(label_catalogs={'BETA': catalog}), False),
            ('same-team-registration',
             dict(label_catalogs={'ALPHA': catalog}), True),
            ('same-team-owned-pc-selection',
             dict(balsa_settings=leftover, settings_team='ALPHA'),
             True),
        ]
        for name, options, marked in cases:
            dest, wings, errors = export_wings(
                [self.path, self.csv], self.root / name, **options)
            self.assertFalse(errors, (name, errors))
            for part in wings[0]['outputs']:
                entities = read_entities((dest / part['path']).read_bytes())
                self.assertEqual(any(e['layer'] == 'TEXT' for e in entities),
                                 marked and part['kind'] != 'cnc',
                                 (name, part['kind']))
            self.assertNotIn('test-catalog.json',
                             (dest / 'manifest.json').read_text(encoding='utf8'))

    def test_wrong_team(self):
        dest, wings, errors = self.run_rules(EXAMPLES / 'example.json')
        self.assertIsNone(dest)
        self.assertEqual(errors[0]['code'], 'input_team_mismatch')

    def test_reject_two_rules(self):
        other = self.root / 'other.json'
        save_team_rules(other, self.settings, 'BETA')
        dest, wings, errors = self.run_rules(other, self.csv)
        self.assertIsNone(dest)
        self.assertEqual(errors[0]['code'], 'input_ambiguous_processing')

    def test_incomplete_rules_cannot_fall_back(self):
        data = json.loads(self.path.read_bytes())
        del data['processing']['design']['offset_step_clearance_mm']
        self.path.write_text(json.dumps(data), encoding='utf8')
        dest, wings, errors = self.run_rules(EXAMPLES / 'example.json')
        self.assertIsNone(dest)
        self.assertIn('offset_step_clearance_mm', errors[0]['message'])

    def test_invalid_margins(self):
        with self.assertRaises(ValueError):
            example_balsa(triangle_min_hole_margin_mm=5, triangle_hole_margin_mm=2)
        with self.assertRaises(ValueError):
            example_design(offset_step_clearance_mm=0)

    def test_catalog_path_is_never_exported(self):
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            save_team_rules(self.path, Settings(
                balsa=example_balsa(label_catalog_path='private.json'),
                dat_master=example_design(), nesting=example_nesting()), 'ALPHA')
        self.assertEqual(before, self.path.read_bytes())
