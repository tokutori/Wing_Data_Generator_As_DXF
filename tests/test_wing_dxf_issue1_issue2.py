"""WingDXF Issue #1 (balsa colours in processing JSON) and
Issue #2 (registered default processing JSON)."""

import json
from pathlib import Path
import shutil
import tempfile
import unittest

from wing_dxf.adapters import parse_processing_settings
from wing_dxf.balsa_settings import BalsaSettings
from wing_dxf.export import export_wings, read_entities
from wing_dxf.settings import (Settings, inputs_with_registered_default,
                               load_settings, save_settings)

from tests.example_settings import PROCESSING, example_kwargs

EXAMPLES = Path(__file__).resolve().parents[1] / 'wing_dxf' / 'examples'


def processing_document(**balsa_overrides):
    processing = json.loads(json.dumps(PROCESSING))
    processing['balsa'].update(balsa_overrides)
    return dict(kind='wing-dxf-processing-settings', schema_version=1,
                processing=processing)


class Issue1ColourTests(unittest.TestCase):
    def test_colours_are_required_and_validated(self):
        missing = BalsaSettings().missing_fields()
        self.assertIn('hole_color_aci', missing)
        self.assertIn('label_color_aci', missing)
        for overrides in (dict(hole_color_aci=0), dict(hole_color_aci=256),
                          dict(label_color_aci=1.5),
                          dict(label_color_aci='2'),
                          dict(hole_color_aci=True)):
            with self.subTest(overrides=overrides), \
                    self.assertRaises(ValueError):
                BalsaSettings(**overrides)

    def test_json_colours_reach_individual_and_nesting_dxf(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        settings_path = Path(folder) / 'processing.json'
        settings_path.write_text(json.dumps(processing_document(
            hole_color_aci=5, label_color_aci=3)), encoding='utf-8')
        destination, wings, errors = export_wings(
            [EXAMPLES / 'sample-rib-07.json', settings_path],
            Path(folder) / 'out', **example_kwargs())
        self.assertEqual(errors, [])
        self.assertTrue(wings)
        coloured = 0
        for path in destination.rglob('*.dxf'):
            records = read_entities(path.read_bytes())
            if 'CNC' in path.name or 'マスター' in str(path):
                self.assertTrue(all('color' not in r for r in records))
                continue
            for record in records:
                if record['type'] == 'CIRCLE':
                    self.assertEqual(record.get('color'), 5)
                    coloured += 1
                elif record['layer'] == 'TEXT':
                    self.assertEqual(record.get('color'), 3)
        self.assertTrue(coloured)

    def test_missing_colours_are_reported_not_defaulted(self):
        document = processing_document()
        del document['processing']['balsa']['hole_color_aci']
        del document['processing']['balsa']['label_color_aci']
        parsed = parse_processing_settings(document)
        balsa = BalsaSettings(**(parsed.balsa or {}))
        self.assertEqual(
            [name for name in balsa.missing_fields()
             if name.endswith('_color_aci')],
            ['hole_color_aci', 'label_color_aci'])


class Issue2RegisteredDefaultTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        self.folder = Path(folder)
        self.registered = self.folder / 'processing.local.json'
        self.registered.write_text(
            json.dumps(processing_document(hole_color_aci=5)),
            encoding='utf-8')
        self.shape = EXAMPLES / 'sample-rib-07.json'

    def test_registered_default_is_persisted_and_reused(self):
        settings_file = self.folder / 'settings.json'
        save_settings(settings_file, Settings(
            default_processing_path=str(self.registered)))
        restored = load_settings(settings_file)
        self.assertEqual(restored.default_processing_path,
                         str(self.registered))
        inputs = inputs_with_registered_default(
            [self.shape], restored.default_processing_path)
        self.assertEqual(inputs, (self.registered, self.shape))
        # Generation with only the shape input uses the registered
        # processing JSON (hole colour 5 proves it was applied).
        destination, wings, errors = export_wings(
            list(inputs), self.folder / 'out')
        self.assertEqual(errors, [])
        self.assertTrue(wings)
        colours = {record.get('color')
                   for path in destination.rglob('*.dxf')
                   for record in read_entities(path.read_bytes())
                   if record['type'] == 'CIRCLE'}
        self.assertIn(5, colours)

    def test_explicit_processing_json_wins_over_registered(self):
        explicit = self.folder / 'explicit.json'
        explicit.write_text(json.dumps(processing_document()),
                            encoding='utf-8')
        inputs = inputs_with_registered_default(
            [self.shape, explicit], str(self.registered))
        self.assertEqual(inputs, (self.shape, explicit))

    def test_clearing_registration_removes_default(self):
        settings_file = self.folder / 'settings.json'
        save_settings(settings_file, Settings(
            default_processing_path=str(self.registered)))
        save_settings(settings_file, Settings(default_processing_path=None))
        restored = load_settings(settings_file)
        self.assertIsNone(restored.default_processing_path)
        self.assertEqual(
            inputs_with_registered_default(
                [self.shape], restored.default_processing_path),
            (self.shape,))


if __name__ == '__main__':
    unittest.main()
