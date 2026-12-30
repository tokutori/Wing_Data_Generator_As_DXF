"""Check shared settings and partial success across CSV, JSON, and folders."""

import csv
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from wing_dxf.balsa_settings import BalsaSettings
from wing_dxf.export import export_wings
from wing_dxf.gcode_settings import GCodeSettings
from wing_dxf.settings import Settings, load_settings, save_settings

from tests.example_settings import example_balsa


PACKAGE = Path(__file__).resolve().parents[1] / 'wing_dxf'
SAMPLE = PACKAGE / 'examples' / 'sample-rib-07.csv'
EXPECTED = json.loads((PACKAGE / 'benchmark.json').read_bytes())['output_sha256']


def _add_second_rib(csv_path):
    original = list(csv.reader(io.StringIO(SAMPLE.read_text(encoding='utf-8-sig'))))
    # One measured reference in two groups exercises grouping with no inferred geometry.
    duplicate = [['別番翼-7リブ', *row[1:]] for row in original[1:] if row[1] != 'source']
    invalid = ['不正番翼-8リブ', '不明'] + [''] * (len(original[0]) - 2)
    with csv_path.open('w', encoding='utf-8-sig', newline='') as handle:
        csv.writer(handle).writerows([*original, *duplicate, invalid])


class BatchSettingsTests(unittest.TestCase):
    def test_mixed_inputs_and_partial_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            input_folder = root / '入力'
            input_folder.mkdir()
            csv_path = input_folder / '翼マスター.CSV'
            _add_second_rib(csv_path)
            legacy_path = input_folder / '旧形式.JSON'
            legacy = json.loads(SAMPLE.with_suffix('.json').read_bytes())
            del legacy['spar_hole_index']  # legacy JSON without a spar role
            legacy_path.write_text(json.dumps(legacy), encoding='utf-8')
            empty = root / '空フォルダ'
            empty.mkdir()

            settings = Settings(balsa=example_balsa(),
                                gcode=GCodeSettings(emit=True, origin_side=1))
            target, wings, errors = export_wings(
                [empty, input_folder, csv_path], root / '結果',
                balsa_settings=settings.balsa, gcode_settings=settings.gcode)
            self.assertEqual(len(wings), 3)
            self.assertEqual(len(errors), 3)
            self.assertTrue(any(err['input'] == str(empty) for err in errors))
            self.assertTrue(any(err.get('rib') == '不正番翼-8リブ' for err in errors))
            self.assertTrue(any(err.get('stage') == 'G-code準備' for err in errors))
            self.assertEqual(len(list(target.glob('*/*.dxf'))), 9)
            self.assertFalse(list(target.rglob('*.nc')))
            manifest = json.loads((target / 'manifest.json').read_bytes())
            # Shared manifest is allowlist-built: no original
            # settings object, errors as code/input number/fixed
            # message.  Detailed errors remain the local return.
            self.assertNotIn('settings', manifest)
            self.assertEqual(len(manifest['errors']), len(errors))
            for shared in manifest['errors']:
                self.assertIn('code', shared)
                self.assertIn('input_index', shared)
                self.assertNotIn('input', shared)
            self.assertNotIn(str(root), json.dumps(manifest))
            for wing in wings:
                hashes = {output['kind']: hashlib.sha256((target / output['path']).read_bytes()).hexdigest()
                          for output in wing['outputs']}
                self.assertEqual(hashes, EXPECTED)
                operation = wing['gcode_preparation']
                expected_status = 'preparation_only' if wing['input'] == csv_path.name else 'needs_spar_hole'
                self.assertEqual(operation['status'], expected_status)
                payload = (target / operation['path']).read_bytes()
                self.assertEqual(hashlib.sha256(payload).hexdigest(), operation['sha256'])
                cnc_path = next(out['path'] for out in wing['outputs'] if out['kind'] == 'cnc')
                self.assertIn(cnc_path, payload.decode('utf-8'))

    def test_settings_can_be_reused_and_replaced_between_runs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '設定' / 'settings.json'
            self.assertEqual(load_settings(path), Settings())
            with self.assertRaises(FileNotFoundError):
                load_settings(path, missing_ok=False)
            updated = Settings(BalsaSettings(stringer_offset_mm=18.5),
                               GCodeSettings(emit=True, origin_side=1, planned_directory='CNC出力'))
            save_settings(path, updated)
            self.assertEqual(load_settings(path), updated)
            save_settings(path, Settings())
            self.assertEqual(load_settings(path), Settings())
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_bad_saved_settings_are_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'settings.json'
            path.write_text('{"schema_version":1,"secondary_structure":{"stringer_offset_mm":0}}',
                            encoding='utf-8')
            with self.assertRaises(ValueError):
                load_settings(path)
