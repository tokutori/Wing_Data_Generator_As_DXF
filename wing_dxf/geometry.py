"""Plan flat parts from explicit sketch coordinates in centimetres."""

from dataclasses import dataclass, field
import math

from ._geom import (
    balsa_geometry as balsa,
    inner_rib,
    offset_lines,
    pipeline,
    rib_alignment,
    triangle_details,
    triangle_geometry,
    triangle_region,
)

from .balsa_settings import BalsaSettings, LABELS, measured_strokes


GUIDES = ('chord', 'horizontal', 'stringer', 'trailing')
Point = tuple[float, float, float]


@dataclass(frozen=True)
class Wing:
    name: str
    source: dict
    tolerance: float
    outline: dict
    guides: dict
    rib_boundary: list[Point]
    original_holes: list[dict]
    strokes: list[tuple[Point, Point]]
    triangle_strokes: list[tuple[Point, Point]]
    balsa_settings: BalsaSettings = None
    # Explicit identity (core.Identity) when an input adapter supplied
    # one; None for the legacy name-derived identity (Issue #104).
    identity: object = None


@dataclass(frozen=True)
class Part:
    kind: str
    outline: list[Point]
    holes: list[dict]
    thickness_mm: float
    cutouts: list[list[Point]] = field(default_factory=list)
    marking: list[tuple[Point, Point]] = field(default_factory=list)
    # True when a label exists but did not fit and was omitted (#103).
    label_omitted: bool = False


def _object(value, label):
    if not isinstance(value, dict):
        raise ValueError(f'{label}はJSONオブジェクトで指定してください。')
    return value


def _array(value, label):
    if not isinstance(value, list):
        raise ValueError(f'{label}はJSON配列で指定してください。')
    return value


def _number(value, label):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f'{label}は有限の数で指定してください。')
    return float(value)


def _point(value, label):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f'{label}は座標 [x, y, 0] で指定してください。')
    x, y, z = (_number(coordinate, label) for coordinate in value)
    if z != 0.:
        raise ValueError(f'{label}がXY平面上にありません。')
    return x, y, z


def _line(value, label):
    value = _object(value, label)
    return {end: _point(value.get(end), f'{label}.{end}') for end in ('start', 'end')}


def _settings(value, *, require=False):
    if value is None:
        value = BalsaSettings()
    if not isinstance(value, BalsaSettings):
        raise ValueError('二次構造の共通設定はBalsaSettingsで指定してください。')
    return value.require_complete() if require else value


def _recognize_sketch(value, tolerance):
    sketch = _object(value, 'スケッチ記録')
    lines = _array(sketch.get('lines'), 'スケッチの元線')
    profiles = _array(sketch.get('profiles'), 'スケッチのプロファイル')
    angle = _number(sketch.get('angle_tolerance'), '角度許容差')
    if angle <= 0.:
        raise ValueError('角度許容差は正の値で指定してください。')
    try:
        roles, notes = pipeline.suggest(lines, tolerance, angle)
        if set(roles) != set(pipeline.ROLES):
            raise ValueError('補助線5種を一意に認識できません。' + ' '.join(notes))
        outline = pipeline.prepare_inner_outline(lines, profiles, roles, tolerance).outline
        by_index = {line['index']: line for line in lines}
        return outline, {role: by_index[roles[role]] for role in GUIDES}
    except (AttributeError, KeyError, TypeError) as error:
        raise ValueError('スケッチの元線またはプロファイルの記録形式が不正です。') from error


def read_wing(data, balsa_settings=None, *, rib_number=None,
              label_strokes=None, identity=None):
    """Validate the v1 input without rounding coordinates or inferring roles.

    By default the rib number (and thus the label strokes) is derived
    from ``data['name']`` by the legacy team rule.  An input adapter
    that carries explicit identity passes ``rib_number`` and/or
    ``label_strokes`` (verified strokes, possibly empty) instead, so
    the display name never decides identity or marking (Issue #104).
    """
    settings = _settings(balsa_settings)
    data = _object(data, '翼データ')
    if type(data.get('schema_version')) is not int or data['schema_version'] != 1 or data.get('units') != 'cm':
        raise ValueError('翼データは schema_version 1、units cm で指定してください。')
    name = data.get('name')
    if rib_number is not None:
        number = int(rib_number)
    elif label_strokes is not None:
        # Explicit strokes: the name is a display name only.
        try:
            number = int(balsa.parse_rib_number(name))
        except (TypeError, ValueError):
            number = None
    else:
        number = int(balsa.parse_rib_number(name))
    if number is not None and number < 1:
        raise ValueError('翼番号は1以上で指定してください。')
    # Numbers beyond LABELS (21+) have no label notation and are
    # output label-less with a notice (Issue #103).
    tolerance = _number(data.get('tolerance_cm'), '座標許容差')
    if tolerance <= 0.:
        raise ValueError('座標許容差は正の値で指定してください。')

    if 'sketch' in data:
        if 'inner_outline' in data or 'guides' in data:
            raise ValueError('スケッチ記録と確定済みの輪郭・補助線を同時に指定できません。')
        geometry, guide_data = _recognize_sketch(data['sketch'], tolerance)
    else:
        geometry = _object(data.get('inner_outline'), '内側翼型')
        guide_data = _object(data.get('guides'), '補助線')
    segments = []
    for segment in _array(geometry.get('segments'), '内側翼型の区間'):
        ends = _line(segment, '内側翼型の区間')
        if type(segment.get('line')) is not int or segment['line'] < 0:
            raise ValueError('内側翼型の各区間には元線の整数IDが必要です。')
        segments.append(dict(ends, line=segment['line'],
                             t_start=_number(segment.get('t_start'), '区間の始点パラメータ'),
                             t_end=_number(segment.get('t_end'), '区間の終点パラメータ')))
    if len(segments) < 3 or any(
            edge['end'] != following['start']
            for edge, following in zip(segments, segments[1:] + segments[:1])):
        raise ValueError('内側翼型の区間を端点が完全に連続する閉輪郭として指定してください。')
    outline = dict(
        segments=segments,
        interior_anchor=_point(geometry.get('interior_anchor'), '内側アンカー'),
        connection_anchors=[_point(value, '接続アンカー') for value in
                            _array(geometry.get('connection_anchors'), '接続アンカー')],
    )

    guides = {role: _line(guide_data.get(role), role) for role in GUIDES}
    if any(math.dist(line['start'], line['end']) <= tolerance for line in guides.values()):
        raise ValueError('補助線に長さがない線があります。')

    raw_boundary = data.get('rib_boundary_cm')
    boundary = [edge['start'] for edge in segments] if raw_boundary is None else [
        _point(point, 'リブ外周') for point in _array(raw_boundary, 'リブ外周')]
    original_holes = []
    for index, value in enumerate(_array(data.get('original_holes'), '元円穴')):
        hole = _object(value, '元円穴')
        original_holes.append(dict(
            index=index, center=list(_point(hole.get('center'), '元円穴の中心')),
            radius_cm=_number(hole.get('radius_cm'), '元円穴の半径'),
            construction=False, is2D=True, visible=True, reference=False, linked=False,
        ))

    source = _object(data.get('source', {}), '出典')
    text = (LABELS[number - 1]
            if number is not None and number <= len(LABELS) else None)
    if label_strokes is not None:
        strokes = list(label_strokes)
    elif text is None:
        strokes = []
    elif 'simplex' in data:
        strokes = list(measured_strokes(data['simplex'], text, 10, tolerance))
    else:
        strokes = settings.strokes_for(number, tolerance)
    triangle_strokes = strokes
    if 'triangle_simplex' in data:
        # A separate, smaller label for the triangle part.  The caller
        # supplies the strokes at their own height; it is read from the
        # record and must be a positive finite number of millimetres.
        record = data['triangle_simplex']
        height = record.get('height_mm') if isinstance(record, dict) else None
        if type(height) not in (int, float) or not math.isfinite(height) \
                or height <= 0:
            raise ValueError('三角用Simplex文字の高さ height_mm は正の有限数で指定してください。')
        triangle_strokes = list(measured_strokes(record, text, height, tolerance))
    return Wing(name, source, tolerance, outline, guides, boundary, original_holes,
                strokes, triangle_strokes, settings, identity)


def _glyph_bounds(strokes, tolerance):
    xs = [point[0] for stroke in strokes for point in stroke]
    ys = [point[1] for stroke in strokes for point in stroke]
    # The existing Simplex placement uses a 0.01 mm minimum envelope.
    pad = max(.001, tolerance * 20)
    return [min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad]


def _empty_glyph_box(polygon):
    """Tiny box at the polygon centroid for label-less parts (Issue #103).

    Hole placement still needs a glyph box; a negligible box keeps the
    alignment holes governed by the outline alone.
    """
    cx = sum(point[0] for point in polygon) / len(polygon)
    cy = sum(point[1] for point in polygon) / len(polygon)
    half = 0.01
    return [cx - half, cy - half, cx + half, cy + half]


def _translate(strokes, displacement):
    dx, dy = displacement[:2]
    return [((a[0] + dx, a[1] + dy, a[2]), (b[0] + dx, b[1] + dy, b[2]))
            for a, b in strokes]


def plan_support(wing, balsa_settings=None):
    """Plan only the reinforcement balsa part."""
    settings = _settings(wing.balsa_settings if balsa_settings is None else balsa_settings, require=True)
    tol = wing.tolerance
    guides = wing.guides
    radius = settings.hole_diameter_mm / 20.
    offsets = offset_lines.plan_offsets(
        wing.outline, guides['stringer'], guides['chord'], guides['horizontal'], tol,
        distance_cm=settings.stringer_offset_mm / 10.)
    reinforcement = balsa.strip_polygon(wing.outline, offsets, tol)
    strokes = wing.strokes
    omitted = False
    try:
        if strokes:
            glyph_box = _glyph_bounds(strokes, tol)
            move = balsa.fit_label(reinforcement, offsets, glyph_box, tol,
                                   margin_cm=settings.label_margin_mm / 10.)
        else:
            glyph_box = _empty_glyph_box(reinforcement)
            move = [0., 0., 0.]
        placed_box = [value + move[index % 2]
                      for index, value in enumerate(glyph_box)]
        reinforcement_holes = balsa.fit_holes(
            reinforcement, offsets, placed_box, tol, radius_cm=radius,
            margin_cm=settings.support_hole_margin_mm / 10.)
    except ValueError:
        if not strokes:
            raise
        # Label does not fit: output label-less with a notice (#103).
        strokes, omitted = [], True
        glyph_box = _empty_glyph_box(reinforcement)
        move = [0., 0., 0.]
        reinforcement_holes = balsa.fit_holes(
            reinforcement, offsets, glyph_box, tol, radius_cm=radius,
            margin_cm=settings.support_hole_margin_mm / 10.)
    return Part('balsa', reinforcement, reinforcement_holes, settings.plate_thickness_mm,
                marking=_translate(strokes, move), label_omitted=omitted)


def plan_triangle(wing, balsa_settings=None):
    """Plan only the triangle balsa part; also return layout and region."""
    settings = _settings(wing.balsa_settings if balsa_settings is None else balsa_settings, require=True)
    tol = wing.tolerance
    guides = wing.guides
    radius = settings.hole_diameter_mm / 20.
    layout = triangle_geometry.plan_triangle(
        wing.outline, guides['trailing'], guides['chord'], tol,
        distance_cm=settings.triangle_offset_mm / 10.,
        width_cm=settings.triangle_rectangle_width_mm / 10.,
        depth_cm=settings.triangle_rectangle_depth_mm / 10.)
    region = triangle_region.plan_region(
        wing.outline, layout, guides['chord'], tol, lower_side='containing_rectangle',
        upper_distance_cm=settings.triangle_upper_distance_mm / 10.,
        lower_distance_cm=settings.triangle_lower_distance_mm / 10., hole_radius_cm=radius,
        minimum_margin_cm=settings.triangle_min_hole_margin_mm / 10.)
    triangle_outline = region['polygon']
    triangle_strokes = wing.triangle_strokes
    omitted = False
    for strokes in (triangle_strokes, []):
        glyph_box = (_glyph_bounds(strokes, tol) if strokes
                     else _empty_glyph_box(triangle_outline))
        try:
            fitted = triangle_details.fit_details_adaptive(
                triangle_outline, layout, glyph_box, tol,
                preferred_margin_cm=settings.triangle_hole_margin_mm / 10.,
                minimum_margin_cm=settings.triangle_min_hole_margin_mm / 10.,
                label_margin_cm=settings.label_margin_mm / 10.,
                rectangle_is_hole=True, glyph_strokes=strokes, radius_cm=radius,
                upper_hole_leading_shift_cm=settings.triangle_upper_hole_shift_mm / 10.,
                stroke_shift_reference_cm=settings.triangle_shift_reference_mm / 10.)
        except ValueError:
            if not strokes:
                raise
            # Long labels (14, 17-19) may not fit the triangle;
            # output label-less with a notice (#103).
            omitted = True
            continue
        triangle_strokes = strokes
        break
    triangle = Part('triangle', triangle_outline, fitted['holes'], settings.plate_thickness_mm,
                    cutouts=[layout['rectangle']],
                    marking=_translate(triangle_strokes, fitted['displacement']),
                    label_omitted=omitted)
    return triangle, layout, region


def plan_parts(wing, balsa_settings=None):
    """Recompute all cuts, markings, and transferable holes from the inputs."""
    settings = _settings(wing.balsa_settings if balsa_settings is None else balsa_settings, require=True)
    tol = wing.tolerance
    radius = settings.hole_diameter_mm / 20.
    support = plan_support(wing, settings)
    triangle, _layout, _region = plan_triangle(wing, settings)

    rib_outline = list(balsa._polygon(wing.rib_boundary, tol))
    rib_holes = rib_alignment.merge(
        rib_outline, wing.original_holes,
        dict(schema=1, holes=support.holes + triangle.holes), tol, inner_rib.contained_circles,
        radius_cm=radius)
    rib = Part('cnc', rib_outline, rib_holes, settings.cnc_thickness_mm)
    return support, triangle, rib
