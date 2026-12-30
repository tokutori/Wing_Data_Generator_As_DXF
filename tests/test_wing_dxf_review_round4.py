"""Reproduction tests for the the review review.

CSV assignment checking and conversion must share one format-specific
parse: a leading blank/whitespace line (or a common-settings block
before a batch table) must not hide the referenced DAT from the
assignment check.  Fictional teams/data only.
"""

import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from tests.example_settings import example_kwargs
from wing_dxf.export import export_wings


SAMPLE = Path(__file__).resolve().parents[1] / 'sample'


def assignment(folder, entries, team, filename='assignments.json'):
    files = [dict(path=name, sha256=hashlib.sha256(
        (folder / source).read_bytes()).hexdigest())
        for name, source in entries]
    path = folder / filename
    path.write_text(json.dumps(dict(
        kind='wing-dxf-input-assignments', schema_version=1,
        team=team, files=files)), encoding='utf-8')
    return path


class LeadingBlankLineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.counter = 0

    def copy_sample(self, prefix=''):
        self.counter += 1
        folder = self.root / f'sample{self.counter}'
        shutil.copytree(SAMPLE, folder)
        if prefix:
            text = (folder / 'ribs.csv').read_text(encoding='utf-8')
            (folder / 'ribs.csv').write_text(prefix + text,
                                             encoding='utf-8')
        return folder

    def run_export(self, inputs):
        self.counter += 1
        return export_wings(inputs, self.root / f'out{self.counter}',
                            **example_kwargs())

    def part_hashes(self, destination, wings):
        return {part['kind']: hashlib.sha256(
            (destination / part['path']).read_bytes()).hexdigest()
            for part in wings[0]['outputs']}

    def test_blank_line_dat_only_alpha_rejected(self):
        for prefix in ('\n', '   \n', '\n\n'):
            with self.subTest(prefix=repr(prefix)):
                folder = self.copy_sample(prefix)
                assign = assignment(
                    folder, [('naca3418.dat', 'naca3418.dat')], 'ALPHA')
                destination, wings, errors = self.run_export(
                    [folder / 'ORBIT.json', folder / 'ribs.csv', assign])
                self.assertIsNone(destination)
                self.assertEqual(wings, [])
                self.assertTrue(any(
                    e['code'] == 'input_team_mismatch' for e in errors),
                    errors)

    def test_blank_line_csv_only_orbit_incomplete(self):
        folder = self.copy_sample('\n')
        assign = assignment(folder, [('ribs.csv', 'ribs.csv')], 'ORBIT')
        destination, wings, errors = self.run_export(
            [folder / 'ORBIT.json', folder / 'ribs.csv', assign])
        self.assertIsNone(destination)
        self.assertEqual(wings, [])
        self.assertTrue(any(
            e['code'] == 'input_assignment_incomplete' for e in errors),
            errors)

    def test_blank_line_both_orbit_same_parts_as_no_blank(self):
        plain = self.copy_sample()
        plain_assign = assignment(
            plain, [('ribs.csv', 'ribs.csv'),
                    ('naca3418.dat', 'naca3418.dat')], 'ORBIT')
        plain_dest, plain_wings, plain_errors = self.run_export(
            [plain / 'ORBIT.json', plain / 'ribs.csv', plain_assign])
        self.assertEqual(len(plain_wings), 1, plain_errors)

        folder = self.copy_sample('\n')
        assign = assignment(
            folder, [('ribs.csv', 'ribs.csv'),
                     ('naca3418.dat', 'naca3418.dat')], 'ORBIT')
        destination, wings, errors = self.run_export(
            [folder / 'ORBIT.json', folder / 'ribs.csv', assign])
        self.assertEqual(len(wings), 1, errors)
        self.assertEqual(len(wings[0]['outputs']), 3)
        self.assertEqual(self.part_hashes(destination, wings),
                         self.part_hashes(plain_dest, plain_wings))

    def test_blank_line_swapped_dat_rejected(self):
        folder = self.copy_sample('\n')
        assign = assignment(
            folder, [('ribs.csv', 'ribs.csv'),
                     ('naca3418.dat', 'naca3418.dat')], 'ORBIT')
        data = (folder / 'naca3418.dat').read_bytes()
        (folder / 'naca3418.dat').write_bytes(data + b'\n')
        destination, wings, errors = self.run_export(
            [folder / 'ORBIT.json', folder / 'ribs.csv', assign])
        self.assertIsNone(destination)
        self.assertEqual(wings, [])


BATCH_COMMON_FIRST = (
    '設定名,値\n'
    '固定,1\n'
    'DATファイル,仕上がり翼弦長（mm）,迎角（deg）,桁穴位置,'
    '桁穴直径（mm）,翼番号,マスター番号\n'
    'naca3418.dat,620,-2.5,,42,デモ,7\n'
    '桁穴,1\nストリンガー,1\nオフセット,1\n'
)


class BatchCommonFirstTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.counter = 0

    def make_batch(self, text=BATCH_COMMON_FIRST, encoding='utf-8'):
        self.counter += 1
        folder = self.root / f'batch{self.counter}'
        folder.mkdir()
        shutil.copy(SAMPLE / 'naca3418.dat', folder / 'naca3418.dat')
        (folder / 'batch.csv').write_bytes(text.encode(encoding))
        return folder

    def run_export(self, inputs):
        self.counter += 1
        return export_wings(inputs, self.root / f'out{self.counter}',
                            **example_kwargs(settings_team='ORBIT'))

    def test_common_first_dat_only_alpha_rejected(self):
        folder = self.make_batch()
        assign = assignment(
            folder, [('naca3418.dat', 'naca3418.dat')], 'ALPHA')
        destination, wings, errors = self.run_export(
            [folder / 'batch.csv', assign])
        self.assertIsNone(destination)
        self.assertEqual(wings, [])
        self.assertTrue(any(e['code'] == 'input_team_mismatch'
                            for e in errors), errors)

    def test_common_first_csv_only_orbit_incomplete(self):
        folder = self.make_batch()
        assign = assignment(folder, [('batch.csv', 'batch.csv')], 'ORBIT')
        destination, wings, errors = self.run_export(
            [folder / 'batch.csv', assign])
        self.assertIsNone(destination)
        self.assertEqual(wings, [])
        self.assertTrue(any(
            e['code'] == 'input_assignment_incomplete' for e in errors),
            errors)

    def test_common_first_both_orbit_generates(self):
        folder = self.make_batch()
        assign = assignment(
            folder, [('batch.csv', 'batch.csv'),
                     ('naca3418.dat', 'naca3418.dat')], 'ORBIT')
        destination, wings, errors = self.run_export(
            [folder / 'batch.csv', assign])
        self.assertEqual(len(wings), 1, errors)

    def test_common_first_cp932_both_orbit_generates(self):
        folder = self.make_batch(encoding='cp932')
        assign = assignment(
            folder, [('batch.csv', 'batch.csv'),
                     ('naca3418.dat', 'naca3418.dat')], 'ORBIT')
        destination, wings, errors = self.run_export(
            [folder / 'batch.csv', assign])
        self.assertEqual(len(wings), 1, errors)


PARAMETER_CSV = (
    'rib,dat,chord_mm\n'
    'デモ番翼-7リブ,naca3418.dat,540\n'
)


class ParameterCsvBlankLineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.counter = 0

    def make_parameter(self, prefix=''):
        self.counter += 1
        folder = self.root / f'param{self.counter}'
        folder.mkdir()
        shutil.copy(SAMPLE / 'naca3418.dat', folder / 'naca3418.dat')
        (folder / 'param.csv').write_text(prefix + PARAMETER_CSV,
                                          encoding='utf-8')
        return folder

    def run_export(self, inputs):
        self.counter += 1
        return export_wings(inputs, self.root / f'out{self.counter}',
                            **example_kwargs(settings_team='ORBIT'))

    def test_blank_line_dat_only_alpha_rejected(self):
        folder = self.make_parameter('\n')
        assign = assignment(
            folder, [('naca3418.dat', 'naca3418.dat')], 'ALPHA')
        destination, wings, errors = self.run_export(
            [folder / 'param.csv', assign])
        self.assertIsNone(destination)
        self.assertEqual(wings, [])
        self.assertTrue(any(e['code'] == 'input_team_mismatch'
                            for e in errors), errors)

    def test_blank_line_both_orbit_generates(self):
        folder = self.make_parameter('\n')
        assign = assignment(
            folder, [('param.csv', 'param.csv'),
                     ('naca3418.dat', 'naca3418.dat')], 'ORBIT')
        destination, wings, errors = self.run_export(
            [folder / 'param.csv', assign])
        self.assertEqual(len(wings), 1, errors)


if __name__ == '__main__':
    unittest.main()


class SharedParseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.counter = 0

    def copy_sample(self, prefix=''):
        self.counter += 1
        folder = self.root / f'sample{self.counter}'
        shutil.copytree(SAMPLE, folder)
        if prefix:
            text = (folder / 'ribs.csv').read_text(encoding='utf-8')
            (folder / 'ribs.csv').write_text(prefix + text,
                                             encoding='utf-8')
        return folder

    def run_export(self, inputs):
        self.counter += 1
        return export_wings(inputs, self.root / f'out{self.counter}',
                            **example_kwargs())

    def test_blank_line_quoted_comma_dat_only_alpha(self):
        folder = self.copy_sample('\n')
        (folder / 'naca3418.dat').rename(folder / 'foil,7.dat')
        text = (folder / 'ribs.csv').read_text(encoding='utf-8')
        (folder / 'ribs.csv').write_text(
            text.replace('naca3418.dat', '"foil,7.dat"'),
            encoding='utf-8')
        assign = assignment(folder, [('foil,7.dat', 'foil,7.dat')],
                            'ALPHA')
        destination, wings, errors = self.run_export(
            [folder / 'ORBIT.json', folder / 'ribs.csv', assign])
        self.assertIsNone(destination)
        self.assertEqual(wings, [])
        self.assertTrue(any(e['code'] == 'input_team_mismatch'
                            for e in errors), errors)

    def test_blank_line_display_name_dat_not_reference(self):
        folder = self.copy_sample('\n')
        text = (folder / 'ribs.csv').read_text(encoding='utf-8')
        (folder / 'ribs.csv').write_text(
            text.replace('ORBIT-PANEL-Q-07', 'panel.dat'),
            encoding='utf-8')
        assign = assignment(
            folder, [('ribs.csv', 'ribs.csv'),
                     ('naca3418.dat', 'naca3418.dat')], 'ORBIT')
        destination, wings, errors = self.run_export(
            [folder / 'ORBIT.json', folder / 'ribs.csv', assign])
        self.assertEqual(len(wings), 1, errors)

    def test_blank_line_multiple_rows_second_dat_unregistered(self):
        folder = self.copy_sample('\n')
        shutil.copy(folder / 'naca3418.dat', folder / 'foil8.dat')
        lines = (folder / 'ribs.csv').read_text(
            encoding='utf-8').splitlines()
        row = lines[2].replace('ST-07', 'ST-08').replace(
            'ORBIT-PANEL-Q-07', 'ORBIT-PANEL-Q-08').replace(
            ',7,', ',8,').replace('naca3418.dat', 'foil8.dat')
        (folder / 'ribs.csv').write_text(
            '\n'.join(lines + [row]) + '\n', encoding='utf-8')
        assign = assignment(
            folder, [('ribs.csv', 'ribs.csv'),
                     ('naca3418.dat', 'naca3418.dat')], 'ORBIT')
        destination, wings, errors = self.run_export(
            [folder / 'ORBIT.json', folder / 'ribs.csv', assign])
        self.assertIsNone(destination)
        self.assertEqual(wings, [])
        entry = [e for e in errors
                 if e['code'] == 'input_assignment_incomplete']
        self.assertTrue(entry, errors)
        # Original line number of the second data row (blank line,
        # header, first row, second row) is preserved.
        self.assertEqual(entry[0].get('row'), 4)

    def test_batch_parse_failure_is_not_no_reference(self):
        folder = self.root / 'batchbad'
        folder.mkdir()
        shutil.copy(SAMPLE / 'naca3418.dat', folder / 'naca3418.dat')
        (folder / 'batch.csv').write_text(
            '未知の設定,1\n' + BATCH_COMMON_FIRST, encoding='utf-8')
        assign = assignment(
            folder, [('naca3418.dat', 'naca3418.dat')], 'ALPHA')
        destination, wings, errors = export_wings(
            [folder / 'batch.csv', assign], self.root / 'outbad',
            **example_kwargs(settings_team='ORBIT'))
        self.assertIsNone(destination)
        self.assertEqual(wings, [])
        self.assertTrue(errors)

    def test_verified_dat_bytes_are_converted(self):
        # The bytes whose hash matched the assignment are the bytes
        # conversion reads, even if the file changes afterwards.
        from wing_dxf.export import (_collect_assignments,
                                     _inspect_csv, _read_masters)
        from tests.example_settings import example_balsa, example_design
        folder = self.copy_sample('\n')
        assign = assignment(
            folder, [('ribs.csv', 'ribs.csv'),
                     ('naca3418.dat', 'naca3418.dat')], 'ORBIT')
        files = [(folder / 'ribs.csv').resolve(), assign.resolve()]
        errors, failures = [], []
        _a, _s, _b, verified = _collect_assignments(
            files, errors, failures)
        self.assertEqual(errors, [])
        csv_path = files[0]
        payload = verified[csv_path]
        inspection = _inspect_csv(csv_path, payload)
        _d, before = _read_masters(
            csv_path, example_design(), example_balsa(), team='ORBIT',
            payload=payload, inspection=inspection,
            dat_contents=verified)
        (folder / 'naca3418.dat').write_bytes(b'broken\n')
        _d, after = _read_masters(
            csv_path, example_design(), example_balsa(), team='ORBIT',
            payload=payload, inspection=inspection,
            dat_contents=verified)
        self.assertEqual([m[1] for m in before], [m[1] for m in after])
        self.assertIsNotNone(before[0][1])
