"""Regression tests for nesting holds and pipe-hole tracking.

Synthetic inputs only: renamed copies of the bundled example master
and batch CSVs over the bundled NACA 3418 dat.
"""

import json
import math
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from wing_dxf import export as export_module
from wing_dxf.export import export_wings, wing_identity
from wing_dxf.nesting import NestingSettings

from tests.example_settings import dummy_label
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


def batch_row(chord, master, y, wing='デモ'):
    return f'naca3418.dat,{chord},-2.5,42,{wing},{master},{y}\n'


class WingIdentityTests(unittest.TestCase):
    def test_hyphens_and_left_right_survive(self):
        self.assertEqual(wing_identity('A-左デモ番翼-7'),
                         ('A-左デモ番翼', 7))
        self.assertEqual(wing_identity('A-右デモ番翼-7'),
                         ('A-右デモ番翼', 7))
        self.assertNotEqual(wing_identity('A-左デモ番翼-7'),
                            wing_identity('A-右デモ番翼-7'))

    def test_fullwidth_hyphen_normalises(self):
        self.assertEqual(wing_identity('デモ番翼－7'), ('デモ番翼', 7))
        self.assertEqual(wing_identity('デモ番翼-8マスター'), ('デモ番翼', 8))

    def test_unidentifiable_names(self):
        for name in ('foo', 'デモ番翼-7-8', '番翼-7', None, 7):
            self.assertIsNone(wing_identity(name), name)


class NestingHoldTests(unittest.TestCase):
    def setUp(self):
        self.example = json.loads(
            (EXAMPLES / 'sample-rib-07.json').read_text())

    def run_masters(self, names):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        inputs = Path(folder) / 'mixed'
        inputs.mkdir()
        for index, name in enumerate(names):
            data = dict(self.example)
            data['name'] = name
            if name.endswith('-14'):
                # Label strokes for 7 on a rib named 14: a mismatch
                # the planner must reject.
                data['simplex'] = dummy_label(7)
            (inputs / f'{index}.json').write_text(
                json.dumps(data, ensure_ascii=False))
        destination, wings, errors = export_wings(
            [inputs], Path(folder) / 'out',
            **example_kwargs())
        manifest = json.loads(
            (destination / 'manifest.json').read_text())
        return destination, wings, errors, manifest

    def test_left_right_and_fullwidth_grouping(self):
        _, wings, errors, manifest = self.run_masters(
            ['A-左デモ番翼-7', 'A-右デモ番翼-7', 'デモ番翼－8'])
        self.assertEqual(errors, [])
        labels = {entry['wing'] for entry in manifest['nesting']}
        self.assertEqual(labels,
                         {'A-左デモ番翼', 'A-右デモ番翼', 'デモ番翼'})
        for entry in manifest['nesting']:
            self.assertEqual(len(set(entry['parts'])), 1)

    def test_duplicate_rib_holds_nesting_with_quantities(self):
        _, wings, errors, manifest = self.run_masters(
            ['デモ番翼-7', 'デモ番翼-7'])
        self.assertEqual(len(wings), 2)  # individual DXFs still out
        self.assertEqual(manifest['nesting'], [])
        held = manifest['nesting_held']
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0]['wing'], 'デモ番翼')
        self.assertEqual(held[0]['planned_parts'],
                         {'balsa': 2, 'triangle': 6})
        self.assertTrue(any(error.get('stage') == '板取り保留'
                            for error in errors))

    def test_failed_rib_holds_only_its_wing(self):
        # The 14 copy carries 7's label strokes: a mismatch.
        _, wings, errors, manifest = self.run_masters(
            ['デモ番翼-7', 'デモ番翼-14', '別番翼-8'])
        self.assertEqual({wing['name'] for wing in wings},
                         {'デモ番翼-7', '別番翼-8'})
        labels = {entry['wing'] for entry in manifest['nesting']}
        self.assertEqual(labels, {'別番翼'})
        held = {entry['wing'] for entry in manifest['nesting_held']}
        self.assertEqual(held, {'デモ番翼'})
        self.assertTrue(manifest.get('simplex_issues'))


class PipeTrackingTests(unittest.TestCase):
    def run_batches(self, batches, nesting=True):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        shutil.copy(EXAMPLES / 'naca3418.dat',
                    Path(folder) / 'naca3418.dat')
        selections = []
        for index, rows in enumerate(batches):
            path = Path(folder) / f'batch{index}.csv'
            path.write_text(HEADER + rows, encoding='utf-8')
            selections.append(path)
        destination, wings, errors = export_wings(
            selections, Path(folder) / 'out',
            **example_kwargs(
                nesting_settings=example_nesting() if nesting else None))
        manifest = (json.loads((destination / 'manifest.json').read_text())
                    if destination else None)
        return destination, wings, errors, manifest

    def finals(self, manifest):
        return {entry['rib']: entry['final_offset_mm']['y']
                for entry in manifest['pipe_hole_tracking']}

    def test_same_csv_unifies_to_first_row(self):
        _, _, errors, manifest = self.run_batches(
            [batch_row(620, 7, -6) + batch_row(605, 8, 4)])
        self.assertEqual(errors, [])
        self.assertEqual(self.finals(manifest), {7: -6.0, 8: -6.0})
        reasons = {entry['reason']
                   for entry in manifest['pipe_hole_tracking']}
        self.assertEqual(reasons, {'unified'})
        self.assertTrue(any('同一CSV内の統一' in notice
                            for notice in manifest['notices']))

    def test_same_csv_reverse_order_unifies_to_other_value(self):
        _, _, errors, manifest = self.run_batches(
            [batch_row(605, 8, 4) + batch_row(620, 7, -6)])
        self.assertEqual(errors, [])
        self.assertEqual(self.finals(manifest), {7: 4.0, 8: 4.0})

    def test_split_csvs_keep_values_and_warn(self):
        _, _, errors, manifest = self.run_batches(
            [batch_row(620, 7, -6), batch_row(605, 8, 4)])
        self.assertEqual(errors, [])
        self.assertEqual(self.finals(manifest), {7: -6.0, 8: 4.0})
        self.assertTrue(any('複数ファイル間' in notice
                            for notice in manifest['notices']))
        # Still one wing for nesting.
        self.assertEqual({entry['wing']
                          for entry in manifest['nesting']}, {'デモ番翼'})

    def test_as_specified_produces_no_notice(self):
        _, _, errors, manifest = self.run_batches(
            [batch_row(620, 7, -6)])
        self.assertEqual(errors, [])
        self.assertTrue(all('文字線' in n for n in manifest['notices']))
        entry = manifest['pipe_hole_tracking'][0]
        self.assertEqual(entry['reason'], 'as_specified')
        self.assertEqual(entry['specified_offset_mm'],
                         {'x': 160.0, 'y': -6.0})
        self.assertEqual(entry['final_offset_mm'],
                         {'x': 160.0, 'y': -6.0})

    def test_no_pipe_hole(self):
        header = HEADER.replace('アルミパイプ穴,1', 'アルミパイプ穴,0')
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        shutil.copy(EXAMPLES / 'naca3418.dat',
                    Path(folder) / 'naca3418.dat')
        path = Path(folder) / 'batch.csv'
        path.write_text(header + batch_row(620, 7, -6), encoding='utf-8')
        destination, wings, errors = export_wings(
            [path], Path(folder) / 'out',
            **example_kwargs(nesting_settings=None))
        self.assertEqual(errors, [])
        manifest = json.loads((destination / 'manifest.json').read_text())
        entry = manifest['pipe_hole_tracking'][0]
        self.assertEqual(entry['reason'], 'no_pipe_hole')
        self.assertIsNone(entry['final_offset_mm'])
        self.assertTrue(all('文字線' in n for n in manifest['notices']))

    def test_row_failure_is_traced(self):
        _, wings, errors, manifest = self.run_batches(
            [batch_row(620, 7, -6)
             + 'missing.dat,605,-2.5,42,デモ,8,4\n'])
        self.assertEqual(len(wings), 1)
        failed = [entry for entry in manifest['pipe_hole_tracking']
                  if entry['reason'] == 'row_failed']
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]['rib'], 8)
        self.assertEqual(failed[0]['specified_offset_mm']['y'], 4.0)
        # The failed rib holds the wing's nesting.
        self.assertEqual(manifest['nesting'], [])
        self.assertEqual(len(manifest['nesting_held']), 1)

    def test_no_common_solution_keeps_specified(self):
        # A 34 mm pipe hole cannot clear the 240 mm-chord rib at
        # any y, so unification has no common solution: the
        # specified value is kept and the reason is recorded.
        header = HEADER.replace('アルミパイプ穴直径（mm）,14',
                                'アルミパイプ穴直径（mm）,34')
        header = header.replace('DATファイル,', 'オフセット,0\n桁穴,0\nDATファイル,')
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        shutil.copy(EXAMPLES / 'naca3418.dat',
                    Path(folder) / 'naca3418.dat')
        path = Path(folder) / 'batch.csv'
        path.write_text(header + batch_row(620, 7, -6)
                        + batch_row(240, 8, 4), encoding='utf-8')
        destination, wings, errors = export_wings(
            [path], Path(folder) / 'out',
            **example_kwargs(nesting_settings=None))
        manifest = json.loads((destination / 'manifest.json').read_text())
        reasons = {entry['reason']
                   for entry in manifest['pipe_hole_tracking']}
        self.assertIn('no_common_solution', reasons)
        self.assertTrue(any('共通解がなく' in notice
                            for notice in manifest['notices']))

    def test_y72_both_refused_with_trace(self):
        destination, wings, errors, manifest = self.run_batches(
            [batch_row(620, 7, 72) + batch_row(605, 8, 72)])
        self.assertEqual(wings, [])
        self.assertEqual(len(errors), 2)
        for error in errors:
            trace = error['pipe_hole']
            self.assertEqual(trace['specified_offset_mm']['y'], 72.0)
            # Unified near 67.417 mm, then refused for interference:
            # the candidate is not an adopted final value.
            self.assertIsNone(trace['final_offset_mm'])
            self.assertAlmostEqual(
                trace['rejected_candidate_offset_mm']['y'],
                67.417, delta=0.01)
            self.assertIn('接触・交差・包含', error['message'])
            self.assertTrue(any('干渉' in warning
                                for warning in trace['warnings']))


class CountsAndReuseTests(unittest.TestCase):
    def test_counts_breakdown_and_plan_reuse(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        shutil.copy(EXAMPLES / 'naca3418.dat',
                    Path(folder) / 'naca3418.dat')
        path = Path(folder) / 'batch.csv'
        path.write_text(HEADER + batch_row(620, 7, -6)
                        + batch_row(605, 8, -6), encoding='utf-8')
        real_plan_parts = export_module.plan_parts
        calls = []

        def counting(wing, settings):
            calls.append(wing.name)
            return real_plan_parts(wing, settings)

        with mock.patch.object(export_module, 'plan_parts', counting):
            destination, wings, errors = export_wings(
                [path], Path(folder) / 'out',
                **example_kwargs())
        self.assertEqual(errors, [])
        # One planning per rib, shared by individual DXFs and both
        # nesting kinds (was three per rib).
        self.assertEqual(len(calls), 2)
        manifest = json.loads((destination / 'manifest.json').read_text())
        counts = manifest['counts']
        self.assertEqual(counts['part_dxf'], 6)
        self.assertEqual(counts['master_dxf'], 2)
        self.assertEqual(counts['nesting_dxf'], 2)
        self.assertEqual(counts['total_dxf'], 10)


if __name__ == '__main__':
    unittest.main()
