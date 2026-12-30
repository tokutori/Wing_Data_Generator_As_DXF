"""Pure geometry helpers for the graphical master-settings preview.

The settings dialog draws one generated master (the bundled NACA 3418 at
the configured chord) and lets the user drag its spar hole, stringer guide and
trailing guide.  This module holds every conversion between pointer
positions and ``DatMasterSettings`` values so the interaction logic can
be unit-tested without a display; the Tk widget lives in gui_preview.
"""

import math
from pathlib import Path

from .dat_geometry import parse_dat as parse_dat_file
from .dat_geometry import read_dat
from .dat_master import parse_dat
from .dat_port import master_from_plan, plan_from_settings

_EXAMPLE_DAT = Path(__file__).with_name('examples') / 'naca3418.dat'


def load_preview_points():
    """Normalized points of the bundled preview airfoil."""
    return parse_dat(_EXAMPLE_DAT.read_text(encoding='utf-8'))


def preview_master(settings):
    """The master the preview shows for the given dat-master settings.

    Built with the ported the companion tool geometry (Issue #80), so
    the preview shows the same notches and offset outline the export
    generates.  The name carries rib number 7 in the 番翼-番号 form
    because read_wing derives the label strokes from it; the built-in
    catalog covers that number.
    """
    settings.require_complete()
    if settings.default_chord_mm is None:
        raise ValueError(
            '処理設定が未指定です。不足項目: design.default_chord_mm。')
    chord_mm = settings.default_chord_mm
    data = parse_dat_file(read_dat(_EXAMPLE_DAT))
    plan = plan_from_settings(data, chord_mm / 10., settings)
    surfaces = ((settings.stringer1_surface, settings.stringer2_surface,
                 settings.stringer3_surface)
                if settings.stringer_enabled else ())
    return master_from_plan(
        'プレビュー番翼-7', plan,
        spar_diameter_mm=settings.spar_diameter_mm,
        stringer_surfaces=surfaces,
        trailing_distance_mm=settings.trailing_distance_mm,
        dat_name='naca3418.dat', chord_mm=chord_mm,
        pipe_diameter_mm=(settings.pipe_diameter_mm
                          if settings.pipe_enabled else None))


def _loop_points(segments):
    points = [tuple(segment['start'][:2]) for segment in segments]
    points.append(tuple(segments[-1]['end'][:2]))
    return points


def _pipe_hole(master):
    index = master.get('pipe_hole_index')
    if index is None:
        return None
    hole = master['original_holes'][index]
    return (tuple(hole['center'][:2]), hole['radius_cm'])


def master_geometry(master):
    """Drawable geometry of a generated master, in centimetres.

    ``spar_center`` / ``spar_radius_cm`` are None when the master has
    no spar hole; ``outer_outline`` is None when the master carries
    no separate outer (design) outline.  ``apex`` is the inner
    outline's trailing-edge vertex (the trailing-guide distances
    are measured from it).  ``chord_reference`` is the outer chord the
    settings percentages refer to (the chord guide itself ends at
    the inner outline's apex).
    """
    segments = master['inner_outline']['segments']
    outline = _loop_points(segments)
    guides = master['guides']
    hole = None
    if 'spar_hole_index' in master:
        hole = master['original_holes'][master['spar_hole_index']]
    offset = master.get('outer_outline')
    chord = (tuple(guides['chord']['start'][:2]),
             tuple(guides['chord']['end'][:2]))
    # The settings percentages (spar position, stringer positions)
    # are defined on the plan's outer chord, which the offset
    # outline's apex does not reach; conversions between pointer
    # positions and percentages must use that reference.
    source = master.get('source') or {}
    if source.get('chord_mm'):
        reference = ((0., 0.), (source['chord_mm'] / 10., 0.))
    else:
        reference = chord
    return dict(
        outline=outline,
        apex=max(outline, key=lambda point: point[0]),
        outer_outline=(_loop_points(offset['segments']) if offset else None),
        step_links=[(tuple(link['start'][:2]), tuple(link['end'][:2]))
                    for link in master.get('step_links', [])],
        leading_edge_links=[(tuple(link['start'][:2]),
                             tuple(link['end'][:2]))
                            for link in master.get(
                                'leading_edge_links', [])],
        pipe_hole=_pipe_hole(master),
        offset_outline=None,
        chord=chord,
        chord_reference=reference,
        stringer=(tuple(guides['stringer']['start'][:2]),
                  tuple(guides['stringer']['end'][:2])),
        trailing=(tuple(guides['trailing']['start'][:2]),
                  tuple(guides['trailing']['end'][:2])),
        spar_center=tuple(hole['center'][:2]) if hole else None,
        spar_radius_cm=hole['radius_cm'] if hole else None,
    )


def chord_fraction(point, leading, trailing):
    """Projection of a point onto the chord line, as a fraction 0..1."""
    edge = (trailing[0] - leading[0], trailing[1] - leading[1])
    length_sq = edge[0] ** 2 + edge[1] ** 2
    if length_sq <= 0.:
        raise ValueError('翼弦線の長さが0です。')
    return ((point[0] - leading[0]) * edge[0]
            + (point[1] - leading[1]) * edge[1]) / length_sq


def position_pct(point, leading, trailing):
    """Chord-percentage of a pointer position (spar / stringer drags)."""
    return chord_fraction(point, leading, trailing) * 100.


def spar_diameter_mm(center, rim_point):
    """Spar diameter in mm for a rim handle at the given point."""
    return math.dist(center, rim_point) * 2. * 10.


def trailing_distance_mm(point, apex):
    """Trailing-guide distance in mm for an endpoint at the given point."""
    return math.dist(point, apex) * 10.


def clamp_pct(value):
    return min(99.5, max(0.5, value))


def clamp_diameter_mm(value):
    return min(400., max(1., value))


def clamp_trailing_mm(value):
    return min(400., max(1., value))


# -- secondary structure (balsa) preview ------------------------------------

def _unit(vector):
    length = math.hypot(*vector)
    if length <= 0.:
        raise ValueError('方向ベクトルの長さが0です。')
    return (vector[0] / length, vector[1] / length)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def _points(sequence):
    return [tuple(point[:2]) for point in sequence]


def _hole_list(part):
    return [(tuple(hole['center'][:2]), hole['radius_cm'])
            for hole in part.holes]


def strip_preview(dat_settings, balsa_settings):
    """Drawable geometry of the reinforcement balsa alone.

    Planned independently of the triangle part, so a triangle-side
    failure cannot block this preview (and vice versa).
    """
    from ._geom import offset_lines

    from .geometry import plan_support, read_wing

    master = preview_master(dat_settings)
    wing = read_wing(master, balsa_settings)
    support = plan_support(wing, balsa_settings)
    guides = wing.guides
    offsets = offset_lines.plan_offsets(
        wing.outline, guides['stringer'], guides['chord'], guides['horizontal'],
        wing.tolerance, distance_cm=balsa_settings.stringer_offset_mm / 10.)
    return dict(
        outline=master_geometry(master)['outline'],
        strip=_points(support.outline),
        offsets=[(tuple(segment['start'][:2]), tuple(segment['end'][:2]))
                 for segment in offsets],
        stringer=(tuple(guides['stringer']['start'][:2]),
                  tuple(guides['stringer']['end'][:2])),
        support_holes=_hole_list(support),
    )


def triangle_preview(dat_settings, balsa_settings):
    """Drawable geometry of the triangle balsa alone."""
    from .geometry import plan_triangle, read_wing

    master = preview_master(dat_settings)
    wing = read_wing(master, balsa_settings)
    triangle, layout, region = plan_triangle(wing, balsa_settings)
    guides = wing.guides

    def points(sequence):
        return [tuple(point[:2]) for point in sequence]

    normal = tuple(layout['normal'][:2])
    apex = tuple(layout['apex'][:2])
    leading = tuple(guides['chord']['start'][:2])
    direction = _unit(_sub(apex, leading))
    triangle_holes = _hole_list(triangle)
    upper_hole_index = None
    if triangle_holes:
        def side(center):
            relative = _sub(center, leading)
            return direction[0] * relative[1] - direction[1] * relative[0]
        upper_hole_index = max(range(len(triangle_holes)),
                               key=lambda index: side(triangle_holes[index][0]))
    return dict(
        outline=master_geometry(master)['outline'],
        triangle=points(triangle.outline),
        rectangle=points(layout['rectangle']),
        rect_end=tuple(layout['baseline']['end'][:2]),
        rect_foot=tuple(layout['foot'][:2]),
        rect_normal=normal,
        rect_across=(-normal[1], normal[0]),
        apex=apex,
        leading=leading,
        upper_point=tuple(region['upper_point'][:2]),
        lower_point=tuple(region['lower_point'][:2]),
        triangle_holes=triangle_holes,
        upper_hole_index=upper_hole_index,
    )


def line_distance_mm(point, start, end):
    """Perpendicular distance in mm from a point to a guide line."""
    direction = _unit(_sub(end, start))
    relative = _sub(point, start)
    cross = direction[0] * relative[1] - direction[1] * relative[0]
    return abs(cross) * 10.


def diameter_mm(center, rim_point):
    """Diameter in mm for a rim handle at the given point."""
    return math.dist(center, rim_point) * 2. * 10.


def point_distance_mm(point, origin):
    """Euclidean distance in mm between two points."""
    return math.dist(point, origin) * 10.


def triangle_offset_mm(point, foot, normal):
    """Rectangle placement distance in mm along the front normal."""
    return _dot(_sub(point, foot), normal) * 10.


def rectangle_width_mm(point, end, across):
    """Rectangle width in mm; the rectangle is centred on its end point."""
    return 2. * abs(_dot(_sub(point, end), across)) * 10.


def rectangle_depth_mm(point, end, normal):
    """Rectangle depth in mm from its end edge along the front normal."""
    return _dot(_sub(point, end), normal) * 10.


def shift_delta_mm(start_pointer, pointer, leading, apex):
    """Hole-shift change in mm for a drag toward the leading edge."""
    axis = _unit(_sub(leading, apex))
    return _dot(_sub(pointer, start_pointer), axis) * 10.


def clamp_positive_mm(value, maximum):
    return min(maximum, max(0.5, value))


def clamp_shift_mm(value):
    return min(100., max(0., value))
