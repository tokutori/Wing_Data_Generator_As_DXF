"""Issue #103: label-less output and labels extended to 20."""

import json
from pathlib import Path
import shutil
import tempfile
import unittest

from wing_dxf.balsa_settings import LABELS, BalsaSettings
from wing_dxf.export import export_wings, read_entities
from wing_dxf.nesting import NestingSettings

from tests.example_settings import dummy_settings
from tests.example_settings import (
    example_balsa, example_design, example_kwargs, example_nesting)

EXAMPLES = Path(__file__).resolve().parents[1] / 'wing_dxf' / 'examples'
HEADER = (
    '設定名,値\n'
    'アルミパイプ穴,1\n'
    'アルミパイプ穴位置X（mm）,160\n'
    'アルミパイプ穴直径（mm）,14\n'
    'DATファイル,仕上がり翼弦長（mm）,迎角（deg）,桁穴直径（mm）,'
    '翼番号,マスター番号,アルミパイプ穴位置Y（mm）\n')


def row(chord, master, y):
    return f'naca3418.dat,{chord},-2.5,42,デモ,{master},{y}\n'


class Issue103Tests(unittest.TestCase):
    def run_batch(self, rows):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        shutil.copy(EXAMPLES / 'naca3418.dat', Path(folder) / 'naca3418.dat')
        path = Path(folder) / 'batch.csv'
        path.write_text(HEADER + rows, encoding='utf-8')
        destination, wings, errors = export_wings(
            [path], Path(folder) / 'out', **example_kwargs(balsa_settings=dummy_settings(folder, 7, 18)))
        manifest = json.loads((destination / 'manifest.json').read_text())
        dxf = sorted(str(p.relative_to(destination))
                     for p in destination.rglob('*.dxf'))
        return destination, wings, errors, manifest, dxf

    def test_labels_extended_to_20(self):
        self.assertEqual(len(LABELS), 20)
        self.assertEqual(LABELS[13:], ('xllll', 'xv', 'xvl', 'xvll',
                                       'xvlll', 'xvllll', 'xx'))
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        settings = dummy_settings(directory.name, *range(14, 21))
        for number in range(14, 21):
            self.assertTrue(settings.strokes_for(number, 0.))
        self.assertEqual(settings.strokes_for(21, 0.), [])

    def test_rib18_outputs_with_label(self):
        destination, wings, errors, manifest, dxf = self.run_batch(
            row(620, 18, -6))
        self.assertEqual(errors, [])
        self.assertEqual(len(dxf), 6)  # 3 parts + master + 2 nesting
        support = next(p for p in dxf if '18補強用バルサ' in p
                       and '板取り' not in p)
        records = read_entities((destination / support).read_bytes())
        self.assertTrue(any(r.get('layer') == 'TEXT' for r in records))
        # The synthetic test segment also fits the triangle.
        triangle = next(p for p in dxf if '18三角バルサ' in p
                        and '板取り' not in p)
        records = read_entities((destination / triangle).read_bytes())
        self.assertTrue(any(r.get('layer') == 'TEXT' for r in records))
        self.assertEqual(manifest['notices'], [])

    def test_rib21_outputs_label_less_with_notice(self):
        destination, wings, errors, manifest, dxf = self.run_batch(
            row(620, 21, -6))
        self.assertEqual(errors, [])
        self.assertEqual([w['name'] for w in wings], ['デモ番翼-21マスター'])
        self.assertEqual(len(dxf), 6)  # 3 parts + master + 2 nesting
        support = next(p for p in dxf if '21補強用バルサ' in p
                       and '板取り' not in p)
        records = read_entities((destination / support).read_bytes())
        self.assertFalse(any(r.get('layer') == 'TEXT' for r in records))
        self.assertTrue(any('文字なしで出力' in notice
                            for notice in manifest['notices']),
                        manifest['notices'])
        self.assertTrue(manifest.get('simplex_issues'))
        # Label-less part is nested too.
        self.assertEqual(len(manifest['nesting']), 2)

    def test_label_less_first_row_still_unifies(self):
        # wrong_first equivalent: 21 first (Y=4), rib 7 second (Y=-6).
        destination, wings, errors, manifest, dxf = self.run_batch(
            row(620, 21, 4) + row(605, 7, -6))
        self.assertEqual(errors, [])
        self.assertEqual(len(wings), 2)
        finals = {e['rib']: e['final_offset_mm']['y']
                  for e in manifest['pipe_hole_tracking']}
        self.assertEqual(finals, {21: 4.0, 7: 4.0})
        self.assertTrue(any('同一CSV内の統一' in notice
                            for notice in manifest['notices']),
                        manifest['notices'])


if __name__ == '__main__':
    unittest.main()
