"""Regression tests for the a2ab191 review (Issues #91/#92, #95-#99)."""

import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from wing_dxf import export as export_module
from wing_dxf.build_app import _receipt_ok
from wing_dxf.export import export_wings
from wing_dxf.gui import format_error_lines
from wing_dxf.nesting import NestingSettings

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


def row(chord, master, y, wing):
    return f'naca3418.dat,{chord},-2.5,42,{wing},{master},{y}\n'


class Review2Tests(unittest.TestCase):
    def run_batches(self, batches, header=HEADER):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        shutil.copy(EXAMPLES / 'naca3418.dat',
                    Path(folder) / 'naca3418.dat')
        selections = []
        for index, rows in enumerate(batches):
            path = Path(folder) / f'batch{index}.csv'
            path.write_text(header + rows, encoding='utf-8')
            selections.append(path)
        destination, wings, errors = export_wings(
            selections, Path(folder) / 'out',
            **example_kwargs())
        manifest = (json.loads((destination / 'manifest.json').read_text())
                    if destination else None)
        return destination, wings, errors, manifest

    def finals(self, manifest):
        return {entry['rib']: entry['final_offset_mm']['y']
                for entry in manifest['pipe_hole_tracking']}

    def test_mixed_width_unifies_like_nesting(self):
        # Ａ (fullwidth) and A are one wing for nesting, so the
        # pipe-hole y must unify on the same identity.
        _, wings, errors, manifest = self.run_batches(
            [row(620, 7, -6, 'Ａ') + row(605, 8, 4, 'A')])
        self.assertEqual(errors, [])
        self.assertEqual(self.finals(manifest), {7: -6.0, 8: -6.0})
        self.assertEqual({entry['wing'] for entry in manifest['nesting']},
                         {'A番翼'})
        self.assertTrue(any('同一CSV内の統一' in notice
                            for notice in manifest['notices']))

    def test_mixed_width_reverse_order(self):
        _, _, errors, manifest = self.run_batches(
            [row(605, 8, 4, 'A') + row(620, 7, -6, 'Ａ')])
        self.assertEqual(errors, [])
        self.assertEqual(self.finals(manifest), {7: 4.0, 8: 4.0})

    def test_mixed_width_split_csvs_warn_not_unify(self):
        _, _, errors, manifest = self.run_batches(
            [row(620, 7, -6, 'Ａ'), row(605, 8, 4, 'A')])
        self.assertEqual(errors, [])
        self.assertEqual(self.finals(manifest), {7: -6.0, 8: 4.0})
        self.assertTrue(any('複数ファイル間' in notice
                            for notice in manifest['notices']))
        self.assertEqual({entry['wing'] for entry in manifest['nesting']},
                         {'A番翼'})

    def test_left_right_wings_not_unified(self):
        _, _, errors, manifest = self.run_batches(
            [row(620, 7, -6, '左A') + row(605, 7, 4, '右A')])
        self.assertEqual(errors, [])
        finals = sorted(entry['final_offset_mm']['y']
                        for entry in manifest['pipe_hole_tracking'])
        self.assertEqual(finals, [-6.0, 4.0])
        self.assertEqual({entry['wing'] for entry in manifest['nesting']},
                         {'左A番翼', '右A番翼'})

    def test_case_only_wing_names_keep_all_outputs(self):
        example = json.loads(
            (EXAMPLES / 'sample-rib-07.json').read_text())
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        inputs = Path(folder) / 'in'
        inputs.mkdir()
        for index, name in enumerate(['左-A番翼-7', '左-a番翼-7']):
            data = dict(example)
            data['name'] = name
            (inputs / f'{index}.json').write_text(
                json.dumps(data, ensure_ascii=False))
        destination, wings, errors = export_wings(
            [inputs], Path(folder) / 'out',
            **example_kwargs())
        self.assertEqual(errors, [])
        self.assertEqual(len(wings), 2)
        manifest = json.loads((destination / 'manifest.json').read_text())
        nesting = manifest['nesting']
        self.assertEqual(len(nesting), 4)
        saved = [entry['saved_name'] for entry in nesting]
        # Saved names are unique even case-insensitively, and the
        # original wing label stays traceable.
        self.assertEqual(len({name.casefold() for name in saved}), 4)
        self.assertEqual({entry['wing'] for entry in nesting},
                         {'左-A番翼', '左-a番翼'})
        for entry in nesting:
            self.assertTrue((destination / entry['path']).is_file())
        part_paths = [output['path'] for wing in manifest['wings']
                      for output in wing['outputs']]
        self.assertEqual(len(part_paths), 6)
        self.assertEqual(len({p.casefold() for p in part_paths}), 6)

    def test_folder_enumeration_failure_holds_nesting(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        master = Path(folder) / 'master.json'
        master.write_bytes((EXAMPLES / 'sample-rib-07.json').read_bytes())
        unreadable = Path(folder) / 'unreadable'
        unreadable.mkdir()
        real_iterdir = Path.iterdir

        def failing_iterdir(self):
            if self == unreadable.resolve():
                raise PermissionError('denied (simulated)')
            return real_iterdir(self)

        with mock.patch.object(Path, 'iterdir', failing_iterdir):
            destination, wings, errors = export_wings(
                [master, unreadable], Path(folder) / 'out',
                **example_kwargs())
        self.assertEqual(len(wings), 1)  # individual DXFs still out
        manifest = json.loads((destination / 'manifest.json').read_text())
        self.assertEqual(manifest['nesting'], [])
        self.assertEqual(len(manifest['nesting_held']), 1)
        self.assertTrue(any('識別できない' in entry['reason']
                            for entry in manifest['nesting_held']))

    def test_empty_folder_does_not_hold_nesting(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        master = Path(folder) / 'master.json'
        master.write_bytes((EXAMPLES / 'sample-rib-07.json').read_bytes())
        empty = Path(folder) / 'empty'
        empty.mkdir()
        destination, wings, errors = export_wings(
            [master, empty], Path(folder) / 'out',
            **example_kwargs())
        self.assertEqual(len(wings), 1)
        self.assertEqual(len(errors), 1)
        manifest = json.loads((destination / 'manifest.json').read_text())
        self.assertEqual(len(manifest['nesting']), 2)
        self.assertEqual(manifest['nesting_held'], [])

    def test_all_failed_trace_visible_without_output_folder(self):
        destination, wings, errors, manifest = self.run_batches(
            [row(620, 7, 72, 'デモ') + row(605, 8, 72, 'デモ')])
        self.assertIsNone(destination)
        self.assertEqual(wings, [])
        lines = '\n'.join(format_error_lines(errors))
        self.assertIn('指定 X=160.000 mm、Y=72.000 mm', lines)
        self.assertIn('拒否した候補', lines)
        self.assertIn('Y=67.417 mm', lines)
        self.assertIn('行目', lines)
        self.assertIn('干渉', lines)

    def test_no_common_solution_adopted_vs_specified(self):
        header = HEADER.replace('アルミパイプ穴直径（mm）,14',
                                'アルミパイプ穴直径（mm）,34')
        header = header.replace('DATファイル,', 'オフセット,0\n桁穴,0\nDATファイル,')
        _, wings, errors, manifest = self.run_batches(
            [row(620, 7, -6, 'デモ') + row(240, 8, 4, 'デモ')],
            header=header)
        tracking = {entry['rib']: entry
                    for entry in manifest['pipe_hole_tracking']}
        # Ground truth first: only rib 7 output, rib 8 has no
        # files.  Whatever the implementation calls the reason,
        # treating the failed rib 8 as adopted must fail here.
        self.assertEqual([wing['name'] for wing in wings],
                         ['デモ番翼-7マスター'])
        output_paths = [output['path'] for wing in manifest['wings']
                        for output in wing['outputs']]
        self.assertTrue(output_paths)
        self.assertFalse(any('-8' in path for path in output_paths))
        rib2 = tracking[8]
        self.assertEqual(rib2['specified_offset_mm']['y'], 4.0)
        self.assertIsNone(rib2['final_offset_mm'])
        self.assertIsNone(rib2['adopted_offset_mm'])
        self.assertEqual(rib2['rejected_candidate_offset_mm']['y'], -6.0)
        self.assertFalse(any('指定値を維持' in notice
                             for notice in manifest['notices']))
        self.assertFalse(any('デモ番翼-8マスター' in notice
                             for notice in manifest['notices']))

    def test_receipt_breakdown_rejects_substituted_error(self):
        hashes = {'balsa': 'x'}
        good = dict(ok=True, wings=2, dxf_files=6, errors=2,
                    gcode_preparations=2,
                    error_stages=['入力', '板取り保留'],
                    sha256={'csv': hashes, 'json': hashes})
        self.assertTrue(_receipt_ok(good, hashes))
        for mutated in (
                dict(good, errors=1),
                dict(good, error_stages=['入力', '入力']),
                dict(good, error_stages=['板取り保留', '板取り保留']),
                dict(good, error_stages=['入力', 'G-code準備'])):
            self.assertFalse(_receipt_ok(mutated, hashes), mutated)


if __name__ == '__main__':
    unittest.main()
