"""Read explicit planar masters, grouped by rib name, from UTF-8 CSV.

Columns (in any order):
    rib,element,x_cm,y_cm,x2_cm,y2_cm,radius_cm,line,t_start,t_end,value
The five coordinate/radius columns may instead all use the ``_mm`` suffix.
``tolerance`` uses ``value`` in the selected coordinate unit. Source-line
parameters remain dimensionless; Simplex height metadata always uses mm.

Elements are inner, interior_anchor, connection_anchor, chord, horizontal,
stringer, trailing, rib_boundary, hole, spar_hole, tolerance, source, simplex,
simplex_text, simplex_font, simplex_height_mm, simplex_rotation_degrees.
``source`` carries the existing source JSON object in value. Explicit Simplex
lines require the four metadata elements. If there are no Simplex elements,
the returned master omits simplex so that shared settings can supply it.

Rows retain their CSV order. No segment is repaired, sorted, joined, rounded,
or classified by geometry. spar_hole alone declares the optional hole role.
"""

import csv
from decimal import Decimal, InvalidOperation
import io
import json
import math
import re


_COMMON = ('rib', 'element', 'line', 't_start', 't_end', 'value')
_COORDINATES = ('x', 'y', 'x2', 'y2', 'radius')
_GUIDES = ('chord', 'horizontal', 'stringer', 'trailing')
_METADATA = ('simplex_text', 'simplex_font', 'simplex_height_mm', 'simplex_rotation_degrees')
_ELEMENTS = frozenset(('inner', 'interior_anchor', 'connection_anchor', 'rib_boundary',
                       'hole', 'spar_hole', 'tolerance', 'source', 'simplex', *_GUIDES, *_METADATA))


def _number(value, column, *, millimetres=False):
    if not value:
        raise ValueError(f'{column}が空です。')
    try:
        if millimetres:
            # Decimal moves the supplied decimal point exactly before its one
            # conversion to the production float coordinates.
            decimal = Decimal(value)
            if not decimal.is_finite():
                raise ValueError('finite coordinate required')
            sign, digits, exponent = decimal.as_tuple()
            result = float(Decimal((sign, digits, exponent - 1)))
        else:
            result = float(value)
    except (ValueError, InvalidOperation, OverflowError) as error:
        raise ValueError(f'{column}は有限の数で指定してください。') from error
    if not math.isfinite(result):
        raise ValueError(f'{column}は有限の数で指定してください。')
    return result


def _integer(value, column):
    if not re.fullmatch(r'[0-9]+', value):
        raise ValueError(f'{column}は0以上の整数で指定してください。')
    try:
        return int(value)
    except ValueError as error:
        raise ValueError(f'{column}は処理可能な長さの0以上の整数で指定してください。') from error


def _unique_json(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'sourceのJSONにキー {key!r} が重複しています。')
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError(f'sourceのJSONに有限でない値 {value!r} は指定できません。')


class _Master:
    def __init__(self, name, unit):
        self.name, self.unit = name, unit
        self.errors = []
        self.segments, self.connections, self.boundary, self.holes, self.strokes = [], [], [], [], []
        self.singles = {}
        self.spar_hole_index = None
        self.first_line = None

    def _once(self, element, value):
        if element in self.singles:
            raise ValueError(f'element={element}を複数指定できません。')
        self.singles[element] = value

    def row(self, values):
        element = values['element']
        if element not in _ELEMENTS:
            raise ValueError(f'element={element!r}は未対応です。')
        suffix = '_' + self.unit
        x, y, x2, y2, radius = (name + suffix for name in _COORDINATES)
        fields = dict(
            inner=(x, y, x2, y2, 'line', 't_start', 't_end'),
            interior_anchor=(x, y), connection_anchor=(x, y), rib_boundary=(x, y),
            hole=(x, y, radius), spar_hole=(x, y, radius),
            simplex=(x, y, x2, y2), tolerance=('value',), source=('value',),
        )
        fields.update({name: (x, y, x2, y2) for name in _GUIDES})
        fields.update({name: ('value',) for name in _METADATA})
        extra = [column for column, value in values.items()
                 if column not in ('rib', 'element', *fields[element]) and value]
        if extra:
            raise ValueError(f'element={element}で使用しない列 {", ".join(extra)} に値があります。')

        def length(column):
            return _number(values[column], column, millimetres=self.unit == 'mm')

        def point(first=x, second=y):
            return [length(first), length(second), 0.0]

        def ends():
            return dict(start=point(), end=point(x2, y2))

        if element == 'inner':
            self.segments.append(dict(ends(), line=_integer(values['line'], 'line'),
                t_start=_number(values['t_start'], 't_start'), t_end=_number(values['t_end'], 't_end')))
        elif element in _GUIDES:
            self._once(element, ends())
        elif element == 'interior_anchor':
            self._once(element, point())
        elif element == 'connection_anchor':
            self.connections.append(point())
        elif element == 'rib_boundary':
            self.boundary.append(point())
        elif element in ('hole', 'spar_hole'):
            hole = dict(center=point(), radius_cm=length(radius))
            if hole['radius_cm'] <= 0:
                raise ValueError(f'{radius}は正の値で指定してください。')
            if element == 'spar_hole':
                if self.spar_hole_index is not None:
                    raise ValueError('spar_holeを複数指定できません。桁穴は1個だけ明示してください。')
                self.spar_hole_index = len(self.holes)
            self.holes.append(hole)
        elif element == 'tolerance':
            tolerance = length('value')
            if tolerance <= 0:
                raise ValueError('toleranceのvalueは正の値で指定してください。')
            self._once(element, tolerance)
        elif element == 'simplex':
            line = ends()
            self.strokes.append([line['start'], line['end']])
        elif element == 'source':
            try:
                source = json.loads(values['value'], object_pairs_hook=_unique_json,
                                    parse_constant=_reject_constant)
                # Numeric overflow such as 1e999 is not a JSON constant token.
                json.dumps(source, allow_nan=False)
            except (ValueError, TypeError, RecursionError) as error:
                raise ValueError('sourceのvalueは重複キー・非有限値のないJSONオブジェクトで指定してください。') from error
            if not isinstance(source, dict):
                raise ValueError('sourceのvalueはJSONオブジェクトで指定してください。')
            self._once(element, source)
        else:
            value = values['value']
            if element in ('simplex_height_mm', 'simplex_rotation_degrees'):
                value = _number(value, 'value')
                if element == 'simplex_height_mm' and value <= 0:
                    raise ValueError('simplex_height_mmは正の値で指定してください。')
            elif not value:
                raise ValueError(f'element={element}のvalueが空です。')
            self._once(element, value)

    def finish(self):
        required = ('tolerance', 'interior_anchor', *_GUIDES)
        missing = [name for name in required if name not in self.singles]
        if missing:
            raise ValueError('必要なelementがありません: ' + ', '.join(missing))
        if len(self.segments) < 3:
            raise ValueError('innerは順序付きの閉輪郭として3区間以上指定してください。')
        if any(edge['end'] != following['start'] for edge, following in
               zip(self.segments, self.segments[1:] + self.segments[:1])):
            raise ValueError('innerの行順が端点の完全に連続する閉輪郭になっていません。')
        if not self.connections:
            raise ValueError('connection_anchorを1個以上指定してください。')
        if self.boundary and len(self.boundary) < 3:
            raise ValueError('rib_boundaryは順序付きの頂点を3個以上指定してください。')
        result = dict(schema_version=1, units='cm', name=self.name,
            source=self.singles.get('source', {}), tolerance_cm=self.singles['tolerance'],
            inner_outline=dict(segments=self.segments, interior_anchor=self.singles['interior_anchor'],
                               connection_anchors=self.connections),
            guides={name: self.singles[name] for name in _GUIDES}, original_holes=self.holes)
        if self.boundary:
            result['rib_boundary_cm'] = self.boundary
        if self.spar_hole_index is not None:
            result['spar_hole_index'] = self.spar_hole_index
        metadata = [name for name in _METADATA if name in self.singles]
        if self.strokes or metadata:
            if not self.strokes or len(metadata) != len(_METADATA):
                raise ValueError('Simplex線にはsimplexとsimplex_text/font/height_mm/rotation_degreesの全指定が必要です。')
            result['simplex'] = dict(text=self.singles['simplex_text'], font=self.singles['simplex_font'],
                height_mm=self.singles['simplex_height_mm'], rotation_degrees=self.singles['simplex_rotation_degrees'],
                strokes=self.strokes)
        return result


def read_csv_masters(raw: bytes):
    """Return ordered ``(rib_name, master_or_None, error_or_None)`` groups.

    File encoding/header/CSV syntax failures raise ValueError. A bad data row
    invalidates only its own rib. A row without a rib is an independent error
    entry, so that valid named ribs can still be processed.
    """
    if not isinstance(raw, bytes):
        raise ValueError('CSV全体: 入力はUTF-8のバイト列で指定してください。')
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError as error:
        raise ValueError('CSV全体: UTF-8またはUTF-8 BOM付きで保存してください。') from error
    if not text.strip() or '\x00' in text:
        raise ValueError('CSV全体: ファイルが空か、NUL文字を含んでいます。')
    reader = csv.reader(io.StringIO(text, newline=''), strict=True)
    header = None
    try:
        for cells in reader:
            if not any(cell.strip() for cell in cells):
                continue
            header = [column.strip() for column in cells]
            break
    except csv.Error as error:
        raise ValueError('CSV全体: カンマ区切りの見出し行を読み取れません。') from error
    if header is None:
        raise ValueError('CSV全体: カンマ区切りの見出し行を読み取れません。')
    if len(header) != len(set(header)) or '' in header:
        raise ValueError('CSV全体: 見出しに空欄または重複する列名があります。')
    common = set(_COMMON)
    schemes = {unit: common | {name + '_' + unit for name in _COORDINATES} for unit in ('cm', 'mm')}
    unit = next((unit for unit, columns in schemes.items() if set(header) == columns), None)
    if unit is None:
        raise ValueError('CSV全体: 見出しはrib,element,x_cm,y_cm,x2_cm,y2_cm,radius_cm,line,t_start,t_end,valueです。'
                         '座標5列はすべて_mmにもできます。単位の混在・列の欠落・未知の列は指定できません。')
    groups, ordered = {}, []
    first_line = reader.line_num
    saw_row = False
    try:
        for cells in reader:
            number = first_line + 1
            first_line = reader.line_num
            if not any(cell.strip() for cell in cells):
                continue
            saw_row = True
            rib_column = header.index('rib')
            name = cells[rib_column].strip() if rib_column < len(cells) else ''
            if not name or any(character in name for character in ('\n', '\r', '\x00')):
                label = f'（rib未指定・CSV {number}行目）'
                ordered.append((label, None, f'CSV {number}行目: ribに改行のないリブ名を指定してください。'))
                continue
            if name not in groups:
                groups[name] = _Master(name, unit)
                groups[name].first_line = number
                ordered.append(groups[name])
            group = groups[name]
            try:
                if len(cells) != len(header):
                    raise ValueError(f'列数が見出しの{len(header)}列と一致しません（{len(cells)}列）。')
                group.row({key: value.strip() for key, value in zip(header, cells)})
            except ValueError as error:
                group.errors.append(f'CSV {number}行目: {error}')
    except csv.Error as error:
        raise ValueError(f'CSV全体: {reader.line_num}行目付近の引用符または区切りが不正です。') from error
    if not saw_row:
        raise ValueError('CSV全体: リブのデータ行がありません。')
    results = []
    for group in ordered:
        if isinstance(group, tuple):
            results.append(group)
            continue
        try:
            if group.errors:
                raise ValueError(' / '.join(group.errors))
            results.append((group.name, group.finish(), None))
        except ValueError as error:
            message = str(error) if group.errors else f'CSV {group.first_line}行目からのリブ: {error}'
            results.append((group.name, None, message))
    return results
