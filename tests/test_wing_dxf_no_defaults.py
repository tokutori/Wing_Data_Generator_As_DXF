"""Processing settings are required input; there are no defaults."""

import shutil
import tempfile
import unittest
from pathlib import Path

from wing_dxf.balsa_settings import BalsaSettings
from wing_dxf.csv_batch import BatchError, parse_batch_csv
from wing_dxf.dat_master import DatMasterSettings
from wing_dxf.export import export_wings
from wing_dxf.nesting import NestingSettings

EXAMPLES = Path(__file__).resolve().parents[1] / 'wing_dxf' / 'examples'


class NoDefaultsTests(unittest.TestCase):
    def test_empty_settings_report_every_missing_field(self):
        self.assertEqual(len(BalsaSettings().missing_fields()), 17)
        missing = DatMasterSettings().missing_fields()
        for field in ('trailing_distance_mm', 'angle_of_attack_deg',
                      'spar_enabled', 'pipe_enabled', 'stringer_enabled',
                      'offset_enabled', 'closure_mode'):
            self.assertIn(field, missing)
        self.assertEqual(NestingSettings().missing_fields(), ['emit'])
        self.assertEqual(NestingSettings(emit=False).missing_fields(), [])
        self.assertIn('board_width_mm',
                      NestingSettings(emit=True).missing_fields())

    def test_shape_only_input_without_processing_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            destination, wings, errors = export_wings(
                [EXAMPLES / 'sample-rib-07.csv'], Path(folder) / 'out')
            self.assertEqual(wings, [])
            self.assertEqual(len(errors), 1)
            self.assertIn('処理設定が未指定です', errors[0]['message'])
            self.assertIn('balsa.stringer_offset_mm', errors[0]['message'])
            self.assertIn('balsa.plate_thickness_mm', errors[0]['message'])
            produced = (list(destination.rglob('*.dxf'))
                        if destination else [])
            self.assertEqual(produced, [])

    def test_batch_csv_without_processing_reports_missing_items(self):
        text = ('DATファイル,仕上がり翼弦長（mm）,翼番号,マスター番号\n'
                'naca3418.dat,540,デモ,7\n')
        with self.assertRaises(BatchError) as caught:
            parse_batch_csv(text)
        message = str(caught.exception)
        self.assertIn('処理設定が未指定です', message)
        for item in ('後縁処理', '迎角', '桁穴', 'アルミパイプ穴',
                     'ストリンガー', 'オフセット'):
            self.assertIn(item, message)

    def test_example_json_alone_generates(self):
        with tempfile.TemporaryDirectory() as folder:
            destination, wings, errors = export_wings(
                [EXAMPLES / 'example.json'], Path(folder) / 'out')
            self.assertEqual(errors, [])
            self.assertEqual(len(wings), 1)
            kinds = {output['kind'] for output in wings[0]['outputs']}
            self.assertEqual(kinds, {'balsa', 'triangle', 'cnc'})
            manifest_nesting = list(destination.rglob('*板取り*.dxf'))
            self.assertTrue(manifest_nesting)


if __name__ == '__main__':
    unittest.main()
