"""CSV master input, exact source values and isolated rib-row failures.

The multiple-rib cases deliberately repeat the same synthetic sample-rib
coordinates with two wing names. They are grouping fixtures only.
"""

import copy
import csv
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from wing_dxf.master_csv import read_csv_masters

from tests.example_settings import dummy_label
from tests.example_settings import example_balsa, example_design, example_kwargs, example_nesting


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / 'wing_dxf/examples'
NAME = 'デモ番翼-7リブ'
SECOND = '別番翼-13リブ'
HEADER = ('rib', 'element', 'x_cm', 'y_cm', 'x2_cm', 'y2_cm', 'radius_cm',
          'line', 't_start', 't_end', 'value')


def payload(rows, header=HEADER, *, bom=False, newline='\r\n'):
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=header, lineterminator=newline)
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode('utf-8-sig' if bom else 'utf-8')


def row(element, name=NAME, **values):
    return dict(rib=name, element=element, **values)


class CsvMasterTests(unittest.TestCase):
    def setUp(self):
        self.raw = (EXAMPLES / 'sample-rib-07.csv').read_bytes()
        self.rows = list(csv.DictReader(io.StringIO(self.raw.decode('utf-8-sig'), newline='')))
        self.original = json.loads((EXAMPLES / 'sample-rib-07.json').read_bytes())
        self.expected = {key: value for key, value in self.original.items() if key != 'simplex'}
        self.expected['spar_hole_index'] = 0

    def read_one(self, rows=None, **keywords):
        results = read_csv_masters(self.raw if rows is None else payload(rows, **keywords))
        self.assertEqual(len(results), 1)
        return results[0]

    def successful(self, rows=None, **keywords):
        name, data, error = self.read_one(rows, **keywords)
        self.assertEqual(name, NAME)
        self.assertIsNone(error)
        return data

    def failed(self, rows, pattern):
        name, data, error = self.read_one(rows)
        self.assertEqual(name, NAME)
        self.assertIsNone(data)
        self.assertRegex(error, pattern)
        self.assertIn('CSV ', error)

    def test_excel_sample_roundtrip_preserves_every_source_coordinate_and_partial_interval(self):
        self.assertTrue(self.raw.startswith(b'\xef\xbb\xbf'))
        self.assertIn(b'\r\n', self.raw)
        data = self.successful()
        self.assertEqual(data, self.expected)
        self.assertNotIn('simplex', data)
        self.assertEqual(len(data['inner_outline']['segments']), 130)
        self.assertNotIn('rib_boundary_cm', data)
        self.assertEqual(data['inner_outline']['segments'][0]['t_start'], 0.0)

    def test_column_order_is_named_and_lf_or_crlf_is_accepted(self):
        for header in (HEADER, HEADER[::-1]):
            for newline in ('\n', '\r\n'):
                with self.subTest(header=header, newline=newline):
                    data = self.successful(self.rows, header=header, newline=newline)
                    self.assertEqual(data, self.expected)

    def test_groups_interleaved_ribs_by_name_in_first_seen_order_without_reordering_geometry(self):
        rows = []
        for value in self.rows:
            rows.extend((dict(value, rib=SECOND), value))
        results = read_csv_masters(payload(rows))
        self.assertEqual([name for name, _, _ in results], [SECOND, NAME])
        for name, data, error in results:
            self.assertIsNone(error)
            self.assertEqual(data, dict(self.expected, name=name))

    def test_one_bad_rib_does_not_withhold_the_other_group(self):
        bad = [dict(value, rib=SECOND) for value in self.rows]
        next(value for value in bad if value['element'] == 'inner')['x_cm'] = 'not-a-number'
        results = read_csv_masters(payload(bad + self.rows))
        self.assertEqual(results[0][0], SECOND)
        self.assertIsNone(results[0][1])
        self.assertIn('x_cm', results[0][2])
        self.assertEqual(results[1], (NAME, self.expected, None))

    def test_missing_rib_row_has_a_separate_error_and_named_rib_still_succeeds(self):
        results = read_csv_masters(payload([row('hole', name='', x_cm='0', y_cm='0', radius_cm='1'), *self.rows]))
        self.assertIsNone(results[0][1])
        self.assertIn('rib', results[0][2])
        self.assertEqual(results[1], (NAME, self.expected, None))

    def test_bad_column_count_is_a_named_rib_error_not_a_file_error(self):
        valid = payload([dict(value, rib=SECOND) for value in self.rows])
        # An extra unheaded field is still attributable to the named rib.
        malformed = valid + (NAME + ',hole,0,0,,,1,,,,,unexpected\r\n').encode('utf-8')
        results = read_csv_masters(malformed)
        self.assertEqual(results[0][0], SECOND)
        self.assertIsNone(results[0][2])
        self.assertIsNone(results[1][1])
        self.assertIn('列数', results[1][2])

    def test_unknown_element_and_unexpected_cells_are_reported_at_their_row(self):
        self.failed(self.rows + [row('unknown')], '未対応')
        self.failed(self.rows + [row('hole', x_cm='0', y_cm='0', radius_cm='1', line='7')], '使用しない列')

    def test_required_scalar_elements_cannot_be_duplicated(self):
        for element in ('tolerance', 'interior_anchor', 'chord', 'source'):
            with self.subTest(element=element):
                duplicate = next(value for value in self.rows if value['element'] == element)
                self.failed(self.rows + [duplicate], '複数')

    def test_missing_anchors_guides_or_tolerance_are_per_rib_errors(self):
        for element in ('tolerance', 'interior_anchor', 'connection_anchor', 'horizontal'):
            with self.subTest(element=element):
                self.failed([value for value in self.rows if value['element'] != element],
                            '必要|connection_anchor')

    def test_broken_inner_sequence_is_not_repaired_or_sorted(self):
        first = next(index for index, value in enumerate(self.rows) if value['element'] == 'inner')
        self.rows[first], self.rows[first + 1] = self.rows[first + 1], self.rows[first]
        self.failed(self.rows, '連続')

    def test_original_holes_retain_order_and_spar_role_is_only_the_explicit_marker(self):
        rows = copy.deepcopy(self.rows)
        holes = [value for value in rows if value['element'] in ('hole', 'spar_hole')]
        for value in holes:
            value['element'] = 'hole'
        data = self.successful(rows)
        self.assertNotIn('spar_hole_index', data)
        self.assertEqual(data['original_holes'], self.expected['original_holes'])
        # Mark a smaller added circle deliberately: the reader must not
        # replace this explicit role using a radius/position heuristic.
        rows.append(row('spar_hole', x_cm='10', y_cm='1', radius_cm='0.5'))
        data = self.successful(rows)
        self.assertEqual(data['spar_hole_index'], 1)
        self.assertEqual(data['original_holes'][0],
                         self.expected['original_holes'][0])
        self.assertEqual(data['original_holes'][1]['radius_cm'], 0.5)

    def test_more_than_one_explicit_spar_hole_is_rejected(self):
        rows = copy.deepcopy(self.rows)
        rows.append(row('spar_hole', x_cm='10', y_cm='1', radius_cm='0.5'))
        self.failed(rows, 'spar_holeを複数')

    def test_mm_headers_convert_lengths_and_tolerance_without_changing_dimensionless_parameters(self):
        converted = []
        for value in self.rows:
            record = {}
            for key, cell in value.items():
                if key.endswith('_cm'):
                    record[key[:-3] + '_mm'] = str(Decimal(cell) * 10) if cell else ''
                elif key == 'value' and value['element'] == 'tolerance':
                    record[key] = str(Decimal(cell) * 10)
                else:
                    record[key] = cell
            converted.append(record)
        header = tuple(key[:-3] + '_mm' if key.endswith('_cm') else key for key in HEADER)
        self.assertEqual(self.successful(converted, header=header), self.expected)

    def test_bad_encoding_empty_input_and_invalid_headers_are_file_errors(self):
        for raw in (b'', b' \r\n', b'\xff', 'rib,element'.encode('utf-16'), b'a\x00b',
                    b'rib,rib\r\n', b'rib,element\r\n',
                    payload([], header=HEADER),
                    payload([], header=(*HEADER, 'unused')),
                    ','.join(key.replace('x_cm', 'x_mm') for key in HEADER).encode('utf-8')):
            with self.subTest(raw=raw[:40]):
                with self.assertRaisesRegex(ValueError, 'CSV全体'):
                    read_csv_masters(raw)

    def test_unrecoverable_csv_syntax_is_a_file_error(self):
        malformed = payload(self.rows) + (NAME + ',source,,,,,,,,,"unterminated').encode('utf-8')
        with self.assertRaisesRegex(ValueError, 'CSV全体.*引用符'):
            read_csv_masters(malformed)

    def test_nonfinite_coordinates_integer_line_id_and_empty_endpoint_are_row_errors(self):
        for column, value in (('x_cm', 'nan'), ('y_cm', 'inf'), ('x2_cm', ''),
                              ('line', '543.0'), ('t_start', 'NaN')):
            with self.subTest(column=column):
                rows = copy.deepcopy(self.rows)
                next(record for record in rows if record['element'] == 'inner')[column] = value
                self.failed(rows, column)

    def test_nonpositive_tolerance_or_hole_radius_is_rejected(self):
        for element, column, value in (('tolerance', 'value', '0'),
                                       ('spar_hole', 'radius_cm', '-1')):
            with self.subTest(element=element):
                rows = copy.deepcopy(self.rows)
                next(record for record in rows if record['element'] == element)[column] = value
                self.failed(rows, '正の値')

    def test_source_json_must_be_an_object_with_unique_finite_values(self):
        for source in ('[]', '{"id":1,"id":2}', '{"bad":NaN}', '{"bad":1e999}'):
            with self.subTest(source=source):
                rows = copy.deepcopy(self.rows)
                next(record for record in rows if record['element'] == 'source')['value'] = source
                self.failed(rows, 'source')
        with patch('wing_dxf.master_csv.json.loads', side_effect=RecursionError('decoder nesting limit')):
            self.failed(self.rows, 'source')

    def test_explicit_simplex_lines_with_metadata_are_preserved(self):
        text = dummy_label(13)
        rows = list(self.rows)
        for key in ('text', 'font', 'height_mm', 'rotation_degrees'):
            rows.append(row('simplex_' + key, value=str(text[key])))
        for start, end in text['strokes']:
            rows.append(row('simplex', x_cm=repr(start[0]), y_cm=repr(start[1]),
                            x2_cm=repr(end[0]), y2_cm=repr(end[1])))
        data = self.successful(rows)
        self.assertEqual(data['simplex'], text)

    def test_partial_simplex_specification_is_a_per_rib_error(self):
        self.failed(self.rows + [row('simplex', x_cm='0', y_cm='0', x2_cm='1', y2_cm='1')], '全指定')
        self.failed(self.rows + [row('simplex_font', value='Simplex.shx')], '全指定')

    def test_sample_with_shared_simplex_settings_matches_all_baseline_dxf_hashes(self):
        from wing_dxf.export import encode_part
        from wing_dxf.geometry import plan_parts, read_wing

        data = self.successful()
        actual = {part.kind: hashlib.sha256(encode_part(part, example_balsa())).hexdigest()
                  for part in plan_parts(read_wing(data, example_balsa()))}
        expected = json.loads((ROOT / 'wing_dxf/benchmark.json').read_bytes())['output_sha256']
        self.assertEqual(actual, expected)


if __name__ == '__main__':
    unittest.main()
