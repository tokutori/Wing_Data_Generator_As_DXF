"""Regression tests for the 1d3ec0a review (Issues #100-#102)."""

import json
from pathlib import Path
import shutil
import tempfile
import unittest

from wing_dxf.export import export_wings
from wing_dxf.gui import format_error_lines
from wing_dxf.master_dxf import read_records
from wing_dxf.nesting import NestingSettings

from tests.example_settings import (
    example_balsa, example_design, example_kwargs, example_nesting)

EXAMPLES = Path(__file__).resolve().parents[1] / 'wing_dxf' / 'examples'
HEADER = (
    '設定名,値\n'
    'アルミパイプ穴,1\n'
    'アルミパイプ穴位置X（mm）,160\n'
    'アルミパイプ穴直径（mm）,{diameter}\n'
    'DATファイル,仕上がり翼弦長（mm）,迎角（deg）,桁穴直径（mm）,'
    '翼番号,マスター番号,アルミパイプ穴位置Y（mm）\n')


def row(chord, master, y, wing='デモ'):
    return f'naca3418.dat,{chord},-2.5,42,{wing},{master},{y}\n'


class Review3Tests(unittest.TestCase):
    def run_batches(self, batches, diameter=14):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        shutil.copy(EXAMPLES / 'naca3418.dat',
                    Path(folder) / 'naca3418.dat')
        selections = []
        for index, rows in enumerate(batches):
            path = Path(folder) / f'batch{index}.csv'
            path.write_text(HEADER.format(diameter=diameter) + rows,
                            encoding='utf-8')
            selections.append(path)
        destination, wings, errors = export_wings(
            selections, Path(folder) / 'out',
            **example_kwargs())
        manifest = (json.loads((destination / 'manifest.json').read_text())
                    if destination else None)
        dxf = (sorted(str(path.relative_to(destination))
                      for path in destination.rglob('*.dxf'))
               if destination else [])
        return destination, wings, errors, manifest, dxf

    def master_pipe_offset(self, destination, manifest):
        """Pipe centre minus chord-line start in the master DXF."""
        path = destination / manifest['wings'][0]['master_dxf']['path']
        records = read_records(path.read_bytes())
        chord = next(record for record in records
                     if record['type'] == 'LINE'
                     and record.get('linetype') == 'DASHED')
        pipe = next(record for record in records
                    if record['type'] == 'CIRCLE'
                    and abs(record['radius'] - 7.0) < 1e-6)
        return (pipe['center'][0] - chord['start'][0],
                pipe['center'][1] - chord['start'][1])

    def test_missing_master_number_keeps_normal_row(self):
        for rows, line in (
                (row(620, 7, -6) + row(605, '', 4), 7),
                (row(605, '', 4) + row(620, 7, -6), 6)):
            destination, wings, errors, manifest, dxf = \
                self.run_batches([rows])
            # Normal row: 3 individual DXFs + 1 master DXF.
            self.assertEqual([wing['name'] for wing in wings],
                             ['デモ番翼-7マスター'])
            self.assertEqual(len(dxf), 4)
            self.assertEqual(manifest['nesting'], [])
            self.assertEqual(len(manifest['nesting_held']), 1)
            # The invalid row is excluded from the y decision:
            # the normal row keeps X=160, Y=-6 mm either way round.
            offset = self.master_pipe_offset(destination, manifest)
            self.assertAlmostEqual(offset[0], 160.0, delta=1e-6)
            self.assertAlmostEqual(offset[1], -6.0, delta=1e-6)
            messages = [error['message'] for error in errors]
            self.assertTrue(any(
                f'{line}行目' in message
                and 'マスター番号が空欄' in message
                and '翼番号「デモ」' in message
                for message in messages), messages)
            self.assertTrue(any('batch0.csv' in error['input']
                                for error in errors))

    def test_rejected_wing_candidate_not_announced_as_final(self):
        destination, wings, errors, manifest, dxf = self.run_batches(
            [row(620, 7, 72) + row(605, 8, 72) + row(620, 7, -6, '別')])
        self.assertEqual([wing['name'] for wing in wings],
                         ['別番翼-7マスター'])
        self.assertFalse(any('デモ番翼' in path for path in dxf))
        self.assertFalse(any('最終' in notice
                             for notice in manifest['notices']),
                         manifest['notices'])
        for entry in manifest['pipe_hole_tracking']:
            if entry['wing'] == 'デモ番翼':
                self.assertIsNone(entry['final_offset_mm'])
                self.assertIsNone(entry['adopted_offset_mm'])
                self.assertAlmostEqual(
                    entry['rejected_candidate_offset_mm']['y'],
                    67.417, delta=0.01)
        lines = '\n'.join(format_error_lines(errors))
        self.assertIn('拒否した候補', lines)
        self.assertIn('干渉のため未採用', lines)

    def test_simplex_split_no_cross_file_difference(self):
        # Issue #103: 21 has no label notation but is output label-less,
        # so both ribs appear and the cross-file Y difference is noticed.
        destination, wings, errors, manifest, dxf = self.run_batches(
            [row(620, 21, -6), row(605, 7, 4)])
        self.assertEqual([wing['name'] for wing in wings],
                         ['デモ番翼-21マスター', 'デモ番翼-7マスター'])
        self.assertEqual(errors, [])
        self.assertTrue(any('複数ファイル間' in notice
                            for notice in manifest['notices']),
                        manifest['notices'])
        self.assertTrue(any('文字なしで出力' in notice
                            for notice in manifest['notices']),
                        manifest['notices'])

    def test_simplex_shortage_not_called_interference(self):
        # Issue #103: shortage is a label-less output notice, not an error.
        destination, wings, errors, manifest, dxf = self.run_batches(
            [row(620, 21, -6) + row(605, 7, -6)])
        self.assertEqual([wing['name'] for wing in wings],
                         ['デモ番翼-21マスター', 'デモ番翼-7マスター'])
        self.assertEqual(errors, [])
        self.assertTrue(any('文字なしで出力' in notice
                            for notice in manifest['notices']),
                        manifest['notices'])

    def test_interference_refusal_keeps_candidate_and_grounds(self):
        destination, wings, errors, manifest, dxf = self.run_batches(
            [row(620, 7, -6) + row(500, 8, 4)], diameter=34)
        self.assertEqual([wing['name'] for wing in wings],
                         ['デモ番翼-7マスター'])
        self.assertEqual(len(dxf), 4)
        self.assertEqual(manifest['nesting'], [])
        lines = '\n'.join(format_error_lines(errors))
        self.assertIn('拒否した候補 X=160.000 mm、Y=-6.000 mm'
                      '（干渉のため未採用）', lines)
        self.assertIn('7行目', lines)
        self.assertIn('アルミパイプ穴が', lines)
        self.assertIn('干渉しています', lines)
        # Manifest, notices and the error record agree.
        rib2 = next(entry for entry in manifest['pipe_hole_tracking']
                    if entry['rib'] == 8)
        error_trace = next(error['pipe_hole'] for error in errors
                           if error.get('pipe_hole')
                           and error['pipe_hole']['rib'] == 8)
        for key in ('specified_offset_mm', 'final_offset_mm',
                    'adopted_offset_mm',
                    'rejected_candidate_offset_mm'):
            self.assertEqual(rib2[key], error_trace[key], key)
        self.assertFalse(any('デモ番翼-8マスター' in notice
                             for notice in manifest['notices']))


if __name__ == '__main__':
    unittest.main()
