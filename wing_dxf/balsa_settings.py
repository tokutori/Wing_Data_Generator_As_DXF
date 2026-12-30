"""Dimensions and Simplex label strokes shared by a batch.

There are no built-in default dimensions.  Every dimension must be
supplied through a processing-settings JSON, the processing embedded
in a conversion-request JSON, or the settings dialog (persisted in
settings.json); generation with an unspecified dimension is an error
that names the missing fields.
"""

from dataclasses import dataclass, fields
from functools import cached_property
import json
import math
from pathlib import Path
from types import MappingProxyType
from typing import Optional


LABELS = ('l', 'll', 'lll', 'llll', 'v', 'vl', 'vll', 'vlll', 'vllll',
          'x', 'xl', 'xll', 'xlll', 'xllll', 'xv', 'xvl', 'xvll',
          'xvlll', 'xvllll', 'xx')



def _finite(value, label):
    if type(value) in (int, float):
        try:
            number = float(value)
            if math.isfinite(number):
                return number
        except OverflowError:
            pass
    raise ValueError(f'{label}は有限の数で指定してください。')


def _point(value):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError('Simplex文字の端点は座標 [x, y, 0] で指定してください。')
    point = tuple(_finite(coordinate, 'Simplex文字の端点') for coordinate in value)
    if point[2] != 0.:
        raise ValueError('Simplex文字の端点がXY平面上にありません。')
    return point


def _check_lengths(strokes, tolerance):
    if any(math.dist(start, end) <= tolerance for start, end in strokes):
        raise ValueError('Simplex文字に長さがない線があります。')


def measured_strokes(value, text, height, tolerance):
    """Validate the original measured coordinates and keep the stroke order."""
    if not isinstance(value, dict):
        raise ValueError('Simplex文字はJSONオブジェクトで指定してください。')
    if (value.get('text') != text or value.get('font') != 'Simplex.shx'
            or value.get('height_mm') != height or value.get('rotation_degrees') != 90):
        raise ValueError(f'Simplex.shxの文字 {text}、高さ{height:g} mm、90°の実測線が必要です。')
    lines = value.get('strokes')
    if not isinstance(lines, list):
        raise ValueError('Simplex文字の線はJSON配列で指定してください。')
    if not lines:
        raise ValueError('Simplex文字の実測線がありません。')
    strokes = []
    for line in lines:
        if not isinstance(line, list) or len(line) != 2:
            raise ValueError('Simplex文字の線には両端の座標が必要です。')
        strokes.append((_point(line[0]), _point(line[1])))
    _check_lengths(strokes, tolerance)
    return tuple(strokes)


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'同じキー {key!r} が複数あります。')
        result[key] = value
    return result


def _read_json(path):
    try:
        return json.loads(path.read_bytes(), object_pairs_hook=_unique_keys)
    except (OSError, ValueError) as error:
        raise ValueError(f'Simplexの実測データを読み取れません。{path}。{error}') from error


def _catalog_labels(path):
    catalog = _read_json(path)
    if (not isinstance(catalog, dict) or type(catalog.get('schema_version')) is not int
            or catalog['schema_version'] != 1 or catalog.get('units') != 'cm'
            or not isinstance(catalog.get('labels'), dict)):
        raise ValueError('Simplex実測線カタログは schema_version 1、units cm、labels が必要です。')
    return catalog['labels']


@dataclass(frozen=True)
class BalsaSettings:
    """Millimetre settings for both balsa parts and their alignment holes."""

    stringer_offset_mm: float = None
    hole_diameter_mm: float = None
    triangle_offset_mm: float = None
    triangle_rectangle_width_mm: float = None
    triangle_rectangle_depth_mm: float = None
    triangle_upper_distance_mm: float = None
    triangle_lower_distance_mm: float = None
    triangle_upper_hole_shift_mm: float = None
    support_hole_margin_mm: float = None
    triangle_hole_margin_mm: float = None
    triangle_min_hole_margin_mm: float = None
    label_margin_mm: float = None
    triangle_shift_reference_mm: float = None
    cnc_thickness_mm: float = None
    plate_thickness_mm: float = None
    hole_color_aci: int = None
    label_color_aci: int = None
    label_catalog_path: Optional[str] = None

    REQUIRED_FIELDS = (
        'stringer_offset_mm', 'hole_diameter_mm', 'triangle_offset_mm',
        'triangle_rectangle_width_mm', 'triangle_rectangle_depth_mm',
        'triangle_upper_distance_mm', 'triangle_lower_distance_mm',
        'triangle_upper_hole_shift_mm', 'plate_thickness_mm', 'cnc_thickness_mm',
        'support_hole_margin_mm', 'triangle_hole_margin_mm',
        'triangle_min_hole_margin_mm', 'label_margin_mm', 'triangle_shift_reference_mm',
        'hole_color_aci', 'label_color_aci')

    def missing_fields(self):
        return [name for name in self.REQUIRED_FIELDS
                if getattr(self, name) is None]

    def require_complete(self, label='補強用・三角バルサの処理設定'):
        missing = self.missing_fields()
        if missing:
            raise ValueError(
                f'{label}が未指定です。不足項目: '
                + '、'.join(f'balsa.{name}' for name in missing)
                + '。処理設定JSONまたは設定画面で全項目を指定してください。')
        return self

    def __post_init__(self):
        for item in fields(self):
            if item.name == 'label_catalog_path':
                continue
            if item.name in ('hole_color_aci', 'label_color_aci'):
                value = getattr(self, item.name)
                if value is None:
                    continue
                if type(value) is not int or not 1 <= value <= 255:
                    raise ValueError(
                        f'{item.name}はAutoCAD Color Indexの整数1～255で指定してください。')
                continue
            if getattr(self, item.name) is None:
                continue
            number = _finite(getattr(self, item.name), item.name)
            if item.name in ('triangle_upper_hole_shift_mm', 'triangle_shift_reference_mm'):
                if number < 0.:
                    raise ValueError(f'{item.name}は0以上を指定してください。')
            elif number <= 0.:
                raise ValueError(f'{item.name}は正の値を指定してください。')
            object.__setattr__(self, item.name, number)
        if (self.triangle_min_hole_margin_mm is not None
                and self.triangle_hole_margin_mm is not None
                and self.triangle_min_hole_margin_mm > self.triangle_hole_margin_mm):
            raise ValueError('三角の穴の最小余白は通常余白以下にしてください。')
        if self.label_catalog_path is not None and not isinstance(self.label_catalog_path, str):
            raise ValueError('Simplex実測線カタログのパスは文字列で指定してください。')

    @cached_property
    def label_catalog(self):
        """Load and validate one immutable, 10 mm stroke catalog per settings instance."""
        labels = {}
        if self.label_catalog_path:
            labels = _catalog_labels(Path(self.label_catalog_path).expanduser())
        numbers = {str(number): number for number in range(1, len(LABELS) + 1)}
        strokes = {}
        for key, value in labels.items():
            if key not in numbers:
                raise ValueError(f'Simplex実測線カタログの番号 {key!r} は1～{len(LABELS)}で指定してください。')
            number = numbers[key]
            try:
                strokes[number] = measured_strokes(value, LABELS[number - 1], 10, 0.)
            except ValueError as error:
                raise ValueError(f'Simplex実測線カタログの{number}番。{error}') from error
        return MappingProxyType(strokes)

    def strokes_for(self, number, tolerance):
        """Return measured strokes, or [] when none exist (label-less output).

        It was decided that a rib without measured Simplex
        strokes is output without the label instead of failing; the
        caller records a notice.  Mismatched embedded strokes still
        raise in measured_strokes.
        """
        strokes = self.label_catalog.get(number)
        if strokes is None:
            return []
        _check_lengths(strokes, tolerance)
        return list(strokes)


