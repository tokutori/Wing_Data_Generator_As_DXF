"""CSV batch settings (pure parsing, no Fusion).

Ported from the companion tool for the Fusion-free tools (Issue #80);
the format and parsing rules are shared with the companion tool.
"""
import csv
import io
import math
from dataclasses import dataclass

COLUMNS = ('DATファイル', '翼型名行', '翼弦方向', '仕上がり翼弦長（mm）',
           '後縁処理', '迎角（deg）', '固定',
           '桁穴', '桁穴位置', '桁穴直径（mm）',
           '桁穴オフセット垂線方向（mm）', '桁穴オフセット翼弦方向（mm）',
           'アルミパイプ穴', 'アルミパイプ穴位置X（mm）',
           'アルミパイプ穴位置Y（mm）',
           'アルミパイプ穴直径（mm）',
           'ストリンガー', 'ストリンガー位置1', 'ストリンガー位置2',
           'ストリンガー位置3', 'ストリンガー配置面1', 'ストリンガー配置面2',
           'ストリンガー配置面3', 'ストリンガーの一辺（mm）',
           '前縁穴の短辺（mm）', '前縁穴の長辺（mm）',
           'オフセット', 'オフセット基本（mm）', 'オフセット拡大（mm）',
           'オフセット後縁半径（mm）', '段差余裕（mm）', '翼番号', 'マスター番号')
# Every setting may appear as a table column and be set per row
# (Issue #37); DATファイル and 仕上がり翼弦長 are table-only in
# the other direction (they cannot be common settings).
TABLE_COLUMNS = COLUMNS
REQUIRED_TABLE_COLUMNS = ('DATファイル', '仕上がり翼弦長（mm）')
CLOSURE_LABELS = {
    'sharp': 'sharp', '鋭く尖らせる': 'sharp', '尖らせる': 'sharp',
    'open': 'open', '開いたまま': 'open',
    'straight': 'straight', '末尾と先頭を直線で結ぶ': 'straight',
    '直線で結ぶ': 'straight', '直線': 'straight',
    'loft': 'loft', '滑らかな曲線で結ぶ（ロフト的）': 'loft',
    'ロフト的': 'loft', 'ロフト': 'loft',
}
BOOL_TRUE = ('1',)
BOOL_FALSE = ('0',)
SURFACE_LABELS = {
    'upper': 'upper', '上面': 'upper',
    'lower': 'lower', '下面': 'lower',
    'both': 'both', '両面': 'both',
}
AXIS_LABELS = {'X': 0, 'Y': 1, 'Z': 2}
# No built-in default dimensions: every processing value must come
# from the common block, the row itself, or an explicit fallback
# mapping supplied by the caller (processing-settings JSON or the
# settings dialog).  Unspecified required items are reported.


def decode_csv_bytes(raw):
    """Decode batch CSV bytes to text (Issue #32).

    UTF-8 (with or without a BOM) is tried first; bytes that are
    not valid UTF-8 are decoded as Shift_JIS (cp932), which is
    what the Japanese edition of Excel writes when a sheet is
    saved in its plain "CSV (comma delimited)" format.
    """
    try:
        return raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        return raw.decode('cp932')


class BatchError(ValueError):
    """The CSV cannot be used; the message lists every problem found."""


@dataclass(frozen=True)
class BatchRow:
    line: int
    dat_file: str
    target_chord_cm: float
    closure_mode: str = None
    angle_of_attack_deg: float = None
    spar_hole_ratio: object = None        # None: no spar hole
    spar_hole_diameter_cm: object = None  # set when spar_hole_ratio is set
    first_line_is_name: bool = True
    chord_axis: int = 0
    fix_geometry: bool = True
    spar_hole_offset_cm: float = None
    spar_hole_chord_offset_cm: float = None
    pipe_hole_offset_cm: object = None    # None: no pipe hole
    pipe_hole_diameter_cm: object = None
    stringer_ratios: object = None        # None: no stringer notches
    stringer_side_cm: object = None
    stringer_surfaces: object = None
    leading_edge_width_cm: object = None
    leading_edge_length_cm: object = None
    outline_offset_base_cm: object = None  # None: no offset outline
    outline_offset_wide_cm: object = None
    offset_step_clearance_cm: object = None
    outline_offset_te_radius_cm: object = None
    outline_offset_lower_ratio: float = None
    outline_offset_upper_ratio: float = None
    wing_no: str = ''      # sketch name 「◯番翼-△マスター」 (Issue #8)
    master_no: str = ''


def _number(errors, line, label, raw, *, positive=False):
    try:
        value = float(raw)
    except ValueError:
        errors.append(f'{line}行目: {label}「{raw}」は数値ではありません。')
        return None
    if not math.isfinite(value) or (positive and value <= 0):
        errors.append(f'{line}行目: {label}「{raw}」が有効範囲外です。')
        return None
    return value


def _boolean(errors, line, label, raw, default):
    if not raw:
        return default
    if raw in BOOL_TRUE:
        return True
    if raw in BOOL_FALSE:
        return False
    errors.append(f'{line}行目: {label}「{raw}」が不正です。'
                  '1 / 0 のいずれかです。')
    return default


def _split_sections(text):
    """Split the CSV text into (common settings, table header, rows).

    Common settings map a column name to its raw value; table rows
    are (line, raw cells) pairs. The two sections may appear in
    either order (Issue #31): lines before the table header are
    common settings, and after the header a two-cell
    「name,value」 line naming a setting is still read as a
    common setting. The common block's own header line
    「設定名,値」 is accepted and skipped wherever it appears
    (Issue #36). Structural problems raise BatchError
    immediately.
    """
    reader = csv.reader(io.StringIO(text.lstrip('\ufeff')))
    common = {}
    header = None
    index = {}
    data_rows = []

    def add_common(cells, line):
        name = cells[0]
        if name == '仕上がり翼弦長（mm）':
            raise BatchError(
                f'{line}行目: 仕上がり翼弦長（mm）は共通設定に'
                '書けません。個別設定の表に書いてください。')
        if name not in COLUMNS:
            raise BatchError(f'{line}行目: 未知の設定「{name}」です。')
        if name in common:
            raise BatchError(
                f'{line}行目: 共通設定「{name}」が重複しています。')
        if len(cells) > 2 and any(cells[2:]):
            raise BatchError(
                f'{line}行目: 共通設定「{name}」の列が多すぎます。')
        common[name] = cells[1] if len(cells) > 1 else ''

    for offset, row in enumerate(reader):
        line = offset + 1
        cells = [cell.strip() for cell in row]
        if not any(cells) or cells[0].startswith('#'):
            continue
        if (cells[0] == '設定名' and len(cells) >= 2
                and cells[1] == '値' and not any(cells[2:])):
            continue
        if header is None:
            if cells[0] == 'DATファイル':
                if len(cells) > 1 and not any(
                        cell in COLUMNS for cell in cells[1:]):
                    raise BatchError(
                        f'{line}行目: DATファイルは共通設定に書けません。'
                        '個別設定の表に書いてください。')
                unknown = [name for name in cells if name not in COLUMNS]
                if unknown:
                    raise BatchError(
                        '未知の列があります: ' + '、'.join(unknown))
                duplicated = sorted({name for name in cells
                                     if cells.count(name) > 1})
                if duplicated:
                    raise BatchError(
                        '列が重複しています: ' + '、'.join(duplicated))
                missing = [name for name in REQUIRED_TABLE_COLUMNS
                           if name not in cells]
                if missing:
                    raise BatchError(
                        '必須の列がありません: ' + '、'.join(missing))
                header = cells
                index = {name: header.index(name) for name in header}
                continue
            add_common(cells, line)
            continue
        if (cells[0] in COLUMNS and cells[0] != 'DATファイル'
                and not any(cells[2:])):
            # A 「name,value」 line after the table is a common
            # setting; trailing empty cells (Excel pads rows to
            # the sheet width with commas) do not change that.
            add_common(cells, line)
            continue
        data_rows.append((line, row))
    if header is None:
        raise BatchError('個別設定の表（DATファイルの行）がありません。')
    return common, index, data_rows


def split_batch_sections(text):
    """Format-level parse: (common, column index, data rows).

    This is the single parse that determines the table columns,
    the original line numbers and the referenced DAT files; both
    assignment checking and conversion consume its result.
    """
    return _split_sections(text)


def parse_batch_csv(text, fallback=None, sections=None):
    """Parse CSV text into a list of BatchRow, or raise BatchError.

    ``fallback`` optionally maps column names to raw values supplied
    from outside the CSV (processing-settings JSON / settings
    dialog); it is consulted only where neither the row nor the
    common block specifies a value.  There are no built-in defaults:
    a required item specified nowhere is reported as missing.
    Structural switches (翼型名行, 固定) keep their initial state.
    """
    common, index, data_rows = sections or _split_sections(text)
    if not data_rows and not common:
        raise BatchError('CSVが空です。')
    fallback = fallback or {}

    def cell(row, name):
        position = index.get(name)
        if position is not None and position < len(row):
            value = row[position].strip()
            if value:
                return value
        return common.get(name, '') or fallback.get(name, '')

    errors = []
    result = []
    for line, row in data_rows:
        if not any(value.strip() for value in row):
            continue
        missing = []

        def required(name):
            raw = cell(row, name)
            if not raw:
                missing.append(name)
            return raw

        def number(name, *, positive=False, scale=1.0):
            raw = required(name)
            if not raw:
                return None
            value = _number(errors, line, name, raw, positive=positive)
            return None if value is None else value * scale

        def switch(name):
            raw = required(name)
            if not raw:
                return None
            return _boolean(errors, line, name, raw, None)

        dat_file = required('DATファイル')
        chord = number('仕上がり翼弦長（mm）', positive=True, scale=0.1)
        first_line_is_name = _boolean(errors, line, '翼型名行',
                                      cell(row, '翼型名行'), True)
        axis_raw = cell(row, '翼弦方向')
        chord_axis = 0
        if axis_raw:
            key = axis_raw.upper()
            if key in AXIS_LABELS:
                chord_axis = AXIS_LABELS[key]
            elif key[:1] in AXIS_LABELS and key[1:] in ('方向', ''):
                chord_axis = AXIS_LABELS[key[:1]]
            else:
                errors.append(f'{line}行目: 翼弦方向「{axis_raw}」が不正です。'
                              'X / Y / Z のいずれかです。')
                continue
        mode_raw = required('後縁処理')
        mode = CLOSURE_LABELS.get(mode_raw.lower() if mode_raw.isascii()
                                  else mode_raw, None)
        if mode_raw and mode is None:
            errors.append(f'{line}行目: 後縁処理「{mode_raw}」が不正です。'
                          'sharp / open / straight / loft のいずれかです。')
            continue
        aoa = number('迎角（deg）')
        fix_geometry = _boolean(errors, line, '固定', cell(row, '固定'),
                                True)
        spar = switch('桁穴')
        ratio = diameter = spar_offset = spar_chord_offset = None
        if spar:
            ratio = number('桁穴位置')
            diameter = number('桁穴直径（mm）', positive=True, scale=0.1)
            spar_offset = number('桁穴オフセット垂線方向（mm）', scale=0.1)
            spar_chord_offset = number(
                '桁穴オフセット翼弦方向（mm）', scale=0.1)
        pipe = switch('アルミパイプ穴')
        pipe_offset = pipe_diameter = None
        if pipe:
            pipe_x = number('アルミパイプ穴位置X（mm）', scale=0.1)
            pipe_y = number('アルミパイプ穴位置Y（mm）', scale=0.1)
            pipe_diameter = number('アルミパイプ穴直径（mm）',
                                   positive=True, scale=0.1)
            if pipe_x is not None and pipe_y is not None:
                pipe_offset = (pipe_x, pipe_y)
        stringer = switch('ストリンガー')
        offset = switch('オフセット')
        stringer_ratios = [None, None, None]
        surfaces = [None, None, None]
        side = le_width = le_length = None
        if stringer or offset:
            for position in (1, 2, 3):
                if position == 1 and not stringer:
                    continue
                stringer_ratios[position - 1] = number(
                    f'ストリンガー位置{position}')
        if stringer:
            for position in (1, 2, 3):
                name = f'ストリンガー配置面{position}'
                raw = required(name)
                if raw:
                    value = SURFACE_LABELS.get(
                        raw.lower() if raw.isascii() else raw, None)
                    if value is None:
                        errors.append(
                            f'{line}行目: {name}「{raw}」が不正です。'
                            '上面 / 下面 / 両面 のいずれかです。')
                    surfaces[position - 1] = value
            side = number('ストリンガーの一辺（mm）', scale=0.1)
            le_width = number('前縁穴の短辺（mm）', scale=0.1)
            le_length = number('前縁穴の長辺（mm）', scale=0.1)
        base = wide = te_radius = clearance = None
        if offset:
            base = number('オフセット基本（mm）', scale=0.1)
            wide = number('オフセット拡大（mm）', scale=0.1)
            clearance = number('段差余裕（mm）', positive=True, scale=0.1)
            te_radius = number('オフセット後縁半径（mm）', scale=0.1)
        if missing:
            errors.append(
                f'{line}行目: 処理設定が未指定です。不足項目: '
                + '、'.join(missing)
                + '。共通設定・行指定・処理設定JSON・設定画面の'
                  'いずれかで全項目を指定してください。')
            continue
        if chord is None or aoa is None or mode is None:
            continue
        result.append(BatchRow(
            line, dat_file, chord, mode, aoa,
            ratio if spar else None, diameter if spar else None,
            first_line_is_name=first_line_is_name, chord_axis=chord_axis,
            fix_geometry=fix_geometry,
            spar_hole_offset_cm=spar_offset if spar else None,
            spar_hole_chord_offset_cm=(spar_chord_offset
                                       if spar else None),
            pipe_hole_offset_cm=pipe_offset if pipe else None,
            pipe_hole_diameter_cm=pipe_diameter if pipe else None,
            stringer_ratios=(tuple(stringer_ratios) if stringer
                             else None),
            stringer_side_cm=side if stringer else None,
            stringer_surfaces=tuple(surfaces) if stringer else None,
            leading_edge_width_cm=le_width if stringer else None,
            leading_edge_length_cm=le_length if stringer else None,
            outline_offset_base_cm=base, outline_offset_wide_cm=wide,
            offset_step_clearance_cm=clearance,
            outline_offset_te_radius_cm=te_radius,
            outline_offset_lower_ratio=stringer_ratios[1],
            outline_offset_upper_ratio=stringer_ratios[2],
            wing_no=cell(row, '翼番号'),
            master_no=cell(row, 'マスター番号')))
    if errors:
        raise BatchError('\n'.join(errors))
    if not result:
        raise BatchError('処理する行がありません。')
    return result
