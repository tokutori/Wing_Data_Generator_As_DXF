"""Reproduction tests for the the review review (items 1-2).

Fictional teams/data only.  Item 1: a quoted CSV cell naming a DAT
file with a comma must resolve to the same file for assignment
checking and for conversion.  Item 2: the frozen-app self-test must
read the shared manifest (input_index, no input path) without
KeyError.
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


def assignment(folder, entries, team, filename):
    """entries: list of (relative name, file to hash)."""
    files = [dict(path=name, sha256=hashlib.sha256(
        (folder / source).read_bytes()).hexdigest())
        for name, source in entries]
    path = folder / filename
    path.write_text(json.dumps(dict(
        kind='wing-dxf-input-assignments', schema_version=1,
        team=team, files=files)), encoding='utf-8')
    return path


class QuotedDatReferenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.counter = 0

    def copy_sample(self, rename=True):
        self.counter += 1
        folder = self.root / f'sample{self.counter}'
        shutil.copytree(SAMPLE, folder)
        if rename:
            (folder / 'naca3418.dat').rename(folder / 'foil,7.dat')
            text = (folder / 'ribs.csv').read_text(encoding='utf-8')
            (folder / 'ribs.csv').write_text(
                text.replace('naca3418.dat', '"foil,7.dat"'),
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

    def test_both_registered_orbit_generates_same_parts(self):
        plain = self.copy_sample(rename=False)
        plain_assign = assignment(
            plain, [('ribs.csv', 'ribs.csv'),
                    ('naca3418.dat', 'naca3418.dat')],
            'ORBIT', 'assignments.json')
        plain_dest, plain_wings, plain_errors = self.run_export(
            [plain / 'ORBIT.json', plain / 'ribs.csv', plain_assign])
        self.assertEqual(len(plain_wings), 1, plain_errors)

        folder = self.copy_sample()
        assign = assignment(
            folder, [('ribs.csv', 'ribs.csv'),
                     ('foil,7.dat', 'foil,7.dat')],
            'ORBIT', 'assignments.json')
        destination, wings, errors = self.run_export(
            [folder / 'ORBIT.json', folder / 'ribs.csv', assign])
        self.assertEqual(len(wings), 1, errors)
        self.assertEqual(len(wings[0]['outputs']), 3)
        self.assertEqual(self.part_hashes(destination, wings),
                         self.part_hashes(plain_dest, plain_wings))

    def test_dat_only_alpha_rejected(self):
        folder = self.copy_sample()
        assign = assignment(
            folder, [('foil,7.dat', 'foil,7.dat')],
            'ALPHA', 'assignments.json')
        destination, wings, errors = self.run_export(
            [folder / 'ORBIT.json', folder / 'ribs.csv', assign])
        self.assertIsNone(destination)
        self.assertEqual(wings, [])
        self.assertTrue(any(e['code'] == 'input_team_mismatch'
                            for e in errors), errors)

    def test_plain_name_dat_only_alpha_still_rejected(self):
        folder = self.copy_sample(rename=False)
        assign = assignment(
            folder, [('naca3418.dat', 'naca3418.dat')],
            'ALPHA', 'assignments.json')
        destination, wings, errors = self.run_export(
            [folder / 'ORBIT.json', folder / 'ribs.csv', assign])
        self.assertIsNone(destination)
        self.assertEqual(wings, [])
        self.assertTrue(any(e['code'] == 'input_team_mismatch'
                            for e in errors), errors)

    def test_display_name_ending_dat_is_not_a_reference(self):
        folder = self.copy_sample(rename=False)
        text = (folder / 'ribs.csv').read_text(encoding='utf-8')
        (folder / 'ribs.csv').write_text(
            text.replace('ORBIT-PANEL-Q-07', 'panel.dat'),
            encoding='utf-8')
        assign = assignment(
            folder, [('ribs.csv', 'ribs.csv'),
                     ('naca3418.dat', 'naca3418.dat')],
            'ORBIT', 'assignments.json')
        destination, wings, errors = self.run_export(
            [folder / 'ORBIT.json', folder / 'ribs.csv', assign])
        self.assertEqual(len(wings), 1, errors)

    def test_shift_jis_and_relative_subpath(self):
        folder = self.copy_sample(rename=False)
        sub = folder / '翼型'
        sub.mkdir()
        (folder / 'naca3418.dat').rename(sub / 'foil,7.dat')
        text = (folder / 'ribs.csv').read_text(encoding='utf-8')
        (folder / 'ribs.csv').write_bytes(
            text.replace('naca3418.dat', '"翼型/foil,7.dat"')
            .encode('cp932'))
        assign = assignment(
            folder, [('ribs.csv', 'ribs.csv'),
                     ('翼型/foil,7.dat', '翼型/foil,7.dat')],
            'ORBIT', 'assignments.json')
        destination, wings, errors = self.run_export(
            [folder / 'ORBIT.json', folder / 'ribs.csv', assign])
        self.assertEqual(len(wings), 1, errors)

    def test_multiple_rows_references(self):
        folder = self.copy_sample()
        shutil.copy(folder / 'foil,7.dat', folder / 'foil8.dat')
        lines = (folder / 'ribs.csv').read_text(
            encoding='utf-8').splitlines()
        row = lines[1].replace('ST-07', 'ST-08').replace(
            'ORBIT-PANEL-Q-07', 'ORBIT-PANEL-Q-08').replace(
            ',7,', ',8,').replace('"foil,7.dat"', 'foil8.dat')
        (folder / 'ribs.csv').write_text(
            '\n'.join([lines[0], lines[1], row]) + '\n',
            encoding='utf-8')
        assign = assignment(
            folder, [('ribs.csv', 'ribs.csv'),
                     ('foil,7.dat', 'foil,7.dat')],
            'ORBIT', 'assignments.json')
        destination, wings, errors = self.run_export(
            [folder / 'ORBIT.json', folder / 'ribs.csv', assign])
        self.assertIsNone(destination)
        self.assertEqual(wings, [])
        self.assertTrue(any(
            e['code'] == 'input_assignment_incomplete'
            for e in errors), errors)
        assign = assignment(
            folder, [('ribs.csv', 'ribs.csv'),
                     ('foil,7.dat', 'foil,7.dat'),
                     ('foil8.dat', 'foil8.dat')],
            'ORBIT', 'assignments2.json')
        destination, wings, errors = self.run_export(
            [folder / 'ORBIT.json', folder / 'ribs.csv', assign])
        self.assertEqual(len(wings), 2, errors)

    def test_hash_mismatch_still_rejected(self):
        folder = self.copy_sample()
        assign = assignment(
            folder, [('ribs.csv', 'ribs.csv'),
                     ('foil,7.dat', 'foil,7.dat')],
            'ORBIT', 'assignments.json')
        data = (folder / 'foil,7.dat').read_bytes()
        (folder / 'foil,7.dat').write_bytes(data + b'\n')
        destination, wings, errors = self.run_export(
            [folder / 'ORBIT.json', folder / 'ribs.csv', assign])
        self.assertIsNone(destination)
        self.assertEqual(wings, [])


class SelfTestManifestTests(unittest.TestCase):
    def test_manifest_hashes_by_input_index(self):
        from wing_dxf.gui import _self_test_manifest_hashes
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sources = root / '翼データ'
            sources.mkdir()
            csv_path = sources / 'sample-rib-07.csv'
            csv_path.write_text('x', encoding='utf-8')
            (sources / '旧形式.json').write_text('{}', encoding='utf-8')
            (sources / '不正な入力.json').write_text('{}',
                                                     encoding='utf-8')
            folder = root / 'out'
            folder.mkdir()
            wings = []
            # Simulate export: input_index is assigned by the same
            # enumeration (folder scan, duplicate removal) the
            # helper must use to map it back.  No index is fixed.
            from wing_dxf.core import _encode_records
            from wing_dxf.export import _input_files
            files = list(_input_files([sources, csv_path], [], []))
            index_of = {path.suffix.removeprefix('.'): number + 1
                        for number, path in enumerate(files)
                        if path.name in (csv_path.name, '旧形式.json')}
            for kind in ('csv', 'json'):
                index = index_of[kind]
                outputs = []
                for part_kind in ('support', 'triangle', 'cnc'):
                    name = f'{kind}-{part_kind}.dxf'
                    payload = _encode_records([dict(
                        type='LINE', layer='OUTLINE',
                        start=[0.0, 0.0, 0.0], end=[1.0, 1.0, 0.0])])
                    (folder / name).write_bytes(payload)
                    outputs.append(dict(
                        kind=part_kind, path=name,
                        sha256=hashlib.sha256(payload).hexdigest()))
                prep_name = f'{kind}-prep.txt'
                prep = f'{kind}-prep'.encode()
                (folder / prep_name).write_bytes(prep)
                wings.append(dict(
                    input_index=index, outputs=outputs,
                    gcode_preparation=dict(
                        path=prep_name, status='preparation_only',
                        sha256=hashlib.sha256(prep).hexdigest())))
            manifest = dict(wings=wings)
            hashes = _self_test_manifest_hashes(
                manifest, folder, [sources, csv_path])
            self.assertEqual(sorted(hashes), ['csv', 'json'])
            for group in hashes.values():
                self.assertEqual(sorted(group),
                                 ['cnc', 'support', 'triangle'])


if __name__ == '__main__':
    unittest.main()
