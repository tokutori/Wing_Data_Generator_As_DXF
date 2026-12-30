"""Build schema-v1 masters from the companion tool geometry plans.

Issue #80: the dat geometry (angle of attack, spar hole, stringer
notches, leading-edge notch, offset outline) is computed by the ported
``dat_geometry`` module, exactly as in the companion tool, and converted
here into the master dict the secondary-structure pipeline consumes.

The conversion is a rigid transform into the canonical master frame
(leading edge at the origin, chord on the +x axis), so every in-plane
length and position from the plan is preserved; the angle of attack
itself is recorded in the master source.

The inner outline follows the order of the original construction:
the outer outline is first offset inward as a whole, and the
stringer notches, the leading-edge slot and the trailing processing
are applied on that offset outline.  Since the companion tool
v1.29.0 the plan itself no longer cuts the stringer notches into
the target outline (the original airfoil is kept and the notch
squares' three inner sides are drawn from the corner quadruples),
so the notch detours are spliced into the inner outline here from
those quadruples: a master, like the measured masters, carries
the detour as part of the outline itself.  The leading-edge slot
is treated the same way (the companion tool Issue #38).  The
offset step links and the slot's wall-extension links connecting
the outer and inner outlines are kept alongside, as is the
aluminium-pipe hole (Issue #39 there).  When
no offset is drawn, the main outline takes the offset outline's
place.  The stringer guide is defined
by the stringer notch itself, as in the measured masters (whose
guide endpoints are the exact midpoints of the notch bottom
edges): it joins the bottom-edge midpoints of the one notch cut
into both surfaces, so the reinforcement balsa planned from the
guide always lies over that notch.  A plan without a
both-surfaces notch cannot yield a master.  Since the companion tool
v1.32.0 the plan itself carries the trailing straightening with
the step (endpoints exactly on the requested circle around the
apex, stepped one offset base inside the surface, the runs to the
apex straightened within the shared limit judged on the outer
surface, and the trailing connection to the outer frame as the
extension of the step), so the trailing guide joins the two
outline vertices neighbouring the apex, whose support chains
share the trailing-edge apex as the triangle planning requires.
"""

import math
from pathlib import Path

from .csv_batch import BatchRow
from .dat_geometry import TOLERANCE_CM as PLAN_TOLERANCE_CM
from .dat_geometry import prepare_chord_import
from .dat_master import (DatMasterSettings, _surface_pair,
                         _trailing_vertices)

TOLERANCE_CM = 1e-6


def master_name(wing_no, master_no):
    """Return the 「◯番翼-△マスター」 name; 翼DXF masters need both.

    the companion tool falls back to ``DAT_<翼型名>`` when both numbers
    are empty, but a 翼DXF master must carry a rib number for the label
    strokes, so both numbers are required here.
    """
    wing = (wing_no or '').strip()
    master = (master_no or '').strip()
    if wing and master:
        return f'{wing}番翼-{master}マスター'
    if not wing and not master:
        raise ValueError('翼番号とマスター番号を指定してください'
                         '（翼DXFのマスター名に必要です）。')
    raise ValueError('翼番号とマスター番号は両方指定してください。')


def plan_from_settings(data, chord_cm, settings):
    """Plan the ported geometry from the shared master settings."""
    if not isinstance(settings, DatMasterSettings):
        raise ValueError('マスター生成の共通設定はDatMasterSettingsで指定してください。')
    settings.require_complete()
    if chord_cm is None:
        raise ValueError('形状入力が未指定です。不足項目: chord_mm。')
    stringer = settings.stringer_enabled
    return prepare_chord_import(
        data, target_chord_cm=chord_cm, tolerance_cm=PLAN_TOLERANCE_CM,
        closure_mode=settings.closure_mode,
        angle_of_attack_deg=settings.angle_of_attack_deg,
        spar_hole_ratio=(settings.spar_position_pct / 100.
                         if settings.spar_enabled else None),
        spar_hole_offset_cm=(settings.spar_hole_offset_mm / 10.
                             if settings.spar_enabled else 0.0),
        spar_hole_chord_offset_cm=(settings.spar_chord_offset_mm / 10.
                                   if settings.spar_enabled else 0.0),
        stringer_ratios=((settings.stringer1_position_pct / 100.,
                          settings.stringer2_position_pct / 100.,
                          settings.stringer3_position_pct / 100.)
                         if stringer else None),
        stringer_side_cm=settings.stringer_side_mm / 10. if stringer else None,
        stringer_surfaces=((settings.stringer1_surface,
                            settings.stringer2_surface,
                            settings.stringer3_surface)
                           if stringer else None),
        leading_edge_width_cm=(settings.leading_edge_width_mm / 10.
                               if stringer else None),
        leading_edge_length_cm=(settings.leading_edge_length_mm / 10.
                                if stringer else None),
        outline_offset_base_cm=(settings.offset_base_mm / 10.
                                if settings.offset_enabled else None),
        outline_offset_wide_cm=(settings.offset_wide_mm / 10.
                                if settings.offset_enabled else None),
        outline_offset_lower_ratio=((settings.stringer2_position_pct or 0.) / 100.),
        outline_offset_upper_ratio=((settings.stringer3_position_pct or 0.) / 100.),
        offset_step_clearance_cm=(settings.offset_step_clearance_mm / 10.
                                  if settings.offset_enabled else None),
        outline_offset_te_radius_cm=((settings.offset_te_radius_mm or 0.) / 10.),
        pipe_hole_offset_cm=((settings.pipe_offset_x_mm / 10.,
                              settings.pipe_offset_y_mm / 10.)
                             if settings.pipe_enabled else None),
        pipe_hole_diameter_cm=(settings.pipe_diameter_mm / 10.
                               if settings.pipe_enabled else None),
        spar_hole_diameter_cm=(settings.spar_diameter_mm / 10.
                               if settings.spar_enabled else None),
        trailing_distance_cm=settings.trailing_distance_mm / 10.)


def plan_from_row(data, row, trailing_distance_mm=None,
                  pipe_offset=None, pipe_adjust=True):
    """Plan the ported geometry from one batch-CSV row.

    Mirrors the companion tool's own row-to-plan mapping field for
    field; the batch format is shared between the two tools.
    """
    if not isinstance(row, BatchRow):
        raise ValueError('一括CSVの行はBatchRowで指定してください。')
    if row.chord_axis != 0:
        raise ValueError('翼DXFでは翼弦方向 X のみ対応します。')
    if trailing_distance_mm is None:
        raise ValueError(
            'リブ生成の処理設定が未指定です。不足項目: '
            'design.trailing_distance_mm。')
    return prepare_chord_import(
        data, target_chord_cm=row.target_chord_cm,
        chord_axis=row.chord_axis,
        closure_mode=row.closure_mode,
        angle_of_attack_deg=row.angle_of_attack_deg,
        spar_hole_ratio=row.spar_hole_ratio,
        spar_hole_offset_cm=row.spar_hole_offset_cm or 0.0,
        spar_hole_chord_offset_cm=row.spar_hole_chord_offset_cm or 0.0,
        stringer_ratios=row.stringer_ratios,
        stringer_side_cm=row.stringer_side_cm,
        stringer_surfaces=row.stringer_surfaces,
        leading_edge_width_cm=row.leading_edge_width_cm,
        leading_edge_length_cm=row.leading_edge_length_cm,
        outline_offset_base_cm=row.outline_offset_base_cm,
        outline_offset_wide_cm=row.outline_offset_wide_cm,
        outline_offset_lower_ratio=row.outline_offset_lower_ratio or 0.0,
        outline_offset_upper_ratio=row.outline_offset_upper_ratio or 0.0,
        offset_step_clearance_cm=row.offset_step_clearance_cm,
        outline_offset_te_radius_cm=row.outline_offset_te_radius_cm or 0.0,
        pipe_hole_offset_cm=(pipe_offset if pipe_offset is not None
                             else row.pipe_hole_offset_cm),
        pipe_hole_adjust=pipe_adjust,
        pipe_hole_diameter_cm=row.pipe_hole_diameter_cm,
        spar_hole_diameter_cm=row.spar_hole_diameter_cm,
        trailing_distance_cm=trailing_distance_mm / 10.,
        tolerance_cm=PLAN_TOLERANCE_CM)


def _chord_ends(plan, points):
    """(leading, trailing) 2D chord ends for the plan's final outline.

    The plan carries the chord line whenever a spar hole or stringer
    was planned.  Otherwise the ends are re-derived from the outline
    the way ``build_master`` does: the leading edge is the foremost
    vertex and the apex the unique vertex of maximum projection.
    """
    if plan.chord_line:
        leading = plan.chord_line[0][:2]
        trailing = plan.chord_line[1][:2]
        return leading, trailing
    leading = min(points, key=lambda point: (point[0], abs(point[1])))
    seed = max(points, key=lambda point: point[0])
    direction = (seed[0] - leading[0], seed[1] - leading[1])
    span = math.hypot(*direction)
    direction = (direction[0] / span, direction[1] / span)
    projections = [(point[0] - leading[0]) * direction[0]
                   + (point[1] - leading[1]) * direction[1]
                   for point in points]
    apex = max(projections)
    if sum(1 for value in projections if apex - value <= TOLERANCE_CM) > 1:
        raise ValueError('後縁の頂点を一意に決められません。')
    return leading, points[projections.index(apex)]


def _stringer_marks(plan, surfaces, transform):
    """(upper, lower) endpoints of the stringer guide.

    The plan's notch quads are in request order (upper before lower
    for a both-surfaces entry); each quad is ``(opening_start,
    bottom_start, bottom_end, opening_end)``.  The guide endpoints
    are the midpoints of the two bottom edges of the both-surfaces
    notch: in the measured masters each endpoint is the exact
    midpoint of a bottom-edge segment of the outline (segments
    185/100 of the reference master), so the endpoints lie on the
    inner outline, as the original recognition requires.
    """
    index = 0
    chosen = None
    for surface in surfaces or ():
        if surface == 'both' and chosen is None:
            chosen = index
        index += 2 if surface == 'both' else 1
    if chosen is None or len(plan.stringer_notches) < chosen + 2:
        raise ValueError(
            'ストリンガー補助線は両面のストリンガー切り欠きから定義されます。'
            '両面の切り欠きを含む設定にしてください。')
    marks = []
    for quad in plan.stringer_notches[chosen:chosen + 2]:
        marks.append(transform(((quad[1][0] + quad[2][0]) / 2.,
                                (quad[1][1] + quad[2][1]) / 2.)))
    return marks[0], marks[1]


def _canonical_loop(points):
    """Clean vertex loop: drop consecutive duplicates, start at the
    vertex nearest the leading edge, counter-clockwise."""
    cleaned = []
    for point in points:
        if not cleaned or point != cleaned[-1]:
            cleaned.append(point)
    if len(cleaned) > 1 and cleaned[0] == cleaned[-1]:
        cleaned.pop()
    start = min(range(len(cleaned)),
                key=lambda i: math.dist(cleaned[i], (0., 0.)))
    cleaned = cleaned[start:] + cleaned[:start]
    area = sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2)
               in zip(cleaned, cleaned[1:] + cleaned[:1])) / 2.
    if area < 0.:
        cleaned = [cleaned[0]] + cleaned[1:][::-1]
    return cleaned


def _offset_loop(plan):
    """The plan's offset outline as an ordered list of 2D points."""
    adjacency = {}
    for a, b in plan.offset_edges:
        adjacency.setdefault(a, []).append(b)
        adjacency.setdefault(b, []).append(a)
    order = [plan.offset_edges[0][0]]
    previous, current = None, order[0]
    while True:
        following = [n for n in adjacency[current] if n != previous]
        if not following:
            break
        previous, current = current, following[0]
        if current == order[0]:
            break
        order.append(current)
    return [(plan.offset_points[i][0], plan.offset_points[i][1])
            for i in order]


def _splice_notches(points, quads):
    """Splice notch detours into a loop from corner quadruples.

    Each quad is ``(opening_start, bottom_start, bottom_end,
    opening_end)`` with the opening corners on the loop; the loop
    span between them (the short way round) is replaced by the
    detour through the bottom corners.  Vertices strictly inside
    an opening span are dropped, exactly as the engine's own
    splice did before v1.29.0.
    """
    if not quads:
        return points
    count = len(points)
    edges = [(points[i], points[(i + 1) % count]) for i in range(count)]
    lengths = [math.dist(a, b) for a, b in edges]
    stations = [0.]
    for length in lengths:
        stations.append(stations[-1] + length)
    perimeter = stations[-1]

    def locate(point):
        best = None
        for i, (a, b) in enumerate(edges):
            vx, vy = b[0] - a[0], b[1] - a[1]
            d2 = vx * vx + vy * vy
            t = (0. if d2 == 0 else max(0., min(1.,
                 ((point[0] - a[0]) * vx + (point[1] - a[1]) * vy) / d2)))
            distance = math.dist(point, (a[0] + t * vx, a[1] + t * vy))
            if best is None or distance < best[0]:
                best = (distance, stations[i] + t * lengths[i])
        if best[0] > 1e-6:
            raise ValueError(
                'ストリンガー切り欠きの開口が内側輪郭上にありません。')
        return best[1]

    spans = []
    for quad in quads:
        s_open, s_close = locate(quad[0]), locate(quad[3])
        forward = (s_close - s_open) % perimeter
        if forward <= perimeter / 2:
            spans.append((s_open, s_open + forward, list(quad)))
        else:
            spans.append((s_close, s_close + perimeter - forward,
                          [quad[3], quad[2], quad[1], quad[0]]))
    origin = min(span[0] for span in spans)

    def window(station):
        return origin + (station - origin) % perimeter

    placed = [(window(start), window(start) + (end - start), detour)
              for start, end, detour in spans]
    events = [(window(stations[i]), 1, points[i]) for i in range(count)]
    events += [(start, 0, detour) for start, _, detour in placed]
    events.sort(key=lambda event: (event[0], event[1]))
    loop = []
    for station, kind, payload in events:
        if kind == 0:
            loop.extend(payload)
            continue
        if any(start + 1e-9 < station + shift < end - 1e-9
               for start, end, _ in placed for shift in (0., perimeter)):
            continue
        loop.append(payload)
    cleaned = []
    for point in loop:
        if not cleaned or math.dist(point, cleaned[-1]) > 1e-9:
            cleaned.append(point)
    if len(cleaned) > 1 and math.dist(cleaned[0], cleaned[-1]) <= 1e-9:
        cleaned.pop()
    return cleaned


def master_from_plan(name, plan, *, spar_diameter_mm, stringer_surfaces,
                     trailing_distance_mm, dat_name=None, chord_mm=None,
                     pipe_diameter_mm=None):
    """Convert an ImportPlan into a schema-v1 master dict (centimetres)."""
    if not plan.closed:
        raise ValueError('後縁が閉じていないため翼DXFのマスターにできません'
                         '（後縁処理を確認してください）。')
    if not plan.points:
        raise ValueError('輪郭点がありません。')
    for point in plan.points:
        if abs(point[2]) > PLAN_TOLERANCE_CM:
            raise ValueError('翼型がXY平面上にないため翼DXFのマスターにできません。')
    raw = [(point[0], point[1]) for point in plan.points]
    leading, trailing = _chord_ends(plan, raw)

    # Rigid transform into the canonical frame: leading edge to the
    # origin, chord onto the +x axis.  Lengths are preserved exactly.
    chord_vector = (trailing[0] - leading[0], trailing[1] - leading[1])
    chord_length = math.hypot(*chord_vector)
    cos_a = chord_vector[0] / chord_length
    sin_a = chord_vector[1] / chord_length

    def transform(point):
        return ((point[0] - leading[0]) * cos_a
                + (point[1] - leading[1]) * sin_a,
                -(point[0] - leading[0]) * sin_a
                + (point[1] - leading[1]) * cos_a)

    # The inner outline: the offset outline when the plan carries
    # one (notches and slot already processed on it), else the main
    # outline.
    main_loop = _canonical_loop([transform(point) for point in raw])
    if plan.offset_points:
        points = _canonical_loop(
            [transform(point) for point in _offset_loop(plan)])
    else:
        points = main_loop
    quads = [tuple(transform(corner[:2]) for corner in quad)
             for quad in plan.stringer_notches]
    if plan.leading_edge_notch:
        # The leading-edge slot likewise is not cut by the plan
        # (the companion tool Issue #38); splice its detour in too.
        quads.append(tuple(transform(corner[:2])
                           for corner in plan.leading_edge_notch))
    points = _splice_notches(points, quads)
    count = len(points)

    # The inner outline's apex is its unique rearmost vertex.  It
    # keeps the plan's own coordinates (no snapping): the transform
    # already puts it on the axis, and moving it would distort the
    # outline the plan drew.
    apex_index = max(range(count), key=lambda i: points[i][0])
    if sum(1 for point in points
           if points[apex_index][0] - point[0] <= TOLERANCE_CM) > 1:
        raise ValueError('後縁の頂点を一意に決められません'
                         '（後縁が一点に閉じている翼型のみ対応します）。')
    apex = points[apex_index]
    chord_span = chord_length

    def point3(point):
        return [point[0], point[1], 0.]

    def segments_of(loop):
        size = len(loop)
        return [dict(start=point3(loop[i]),
                     end=point3(loop[(i + 1) % size]),
                     line=i, t_start=0., t_end=1.) for i in range(size)]

    # Trailing guide: since the companion tool v1.32.0 the plan's
    # processed outline already carries the trailing straightening
    # with the step (see the module docstring), so the guide joins
    # the two vertices neighbouring the apex.  The straightening
    # deviation is recomputed on the outer surface for the source
    # record only.
    trailing_radius = trailing_distance_mm / 10.
    if trailing_radius >= chord_span:
        raise ValueError('後縁補助線の距離が翼弦長以上です。')
    step_cm = plan.outline_offset_cm[0] if plan.outline_offset_cm else None
    main_apex = max(range(len(main_loop)),
                    key=lambda i: main_loop[i][0])
    _, _, _, straightened_mm = _trailing_vertices(
        main_loop, main_apex, trailing_radius, step_cm)
    count = len(points)
    # Start/end keep the pre-v1.32.0 assignment: the vertex before
    # the apex in the canonical loop, then the one after it.
    endpoint_start = points[(apex_index - 1) % count]
    endpoint_end = points[(apex_index + 1) % count]
    segments = segments_of(points)

    origin = (0., 0.)
    stringer_upper, stringer_lower = _stringer_marks(
        plan, stringer_surfaces, transform)
    # The last connection anchor is the leading-edge slot reference:
    # the midpoint of the slot's cap edge, a point of the inner
    # outline (the original recognition reads it back from there).
    if plan.leading_edge_notch:
        quad = plan.leading_edge_notch
        slot_anchor = transform(((quad[1][0] + quad[2][0]) / 2.,
                                 (quad[1][1] + quad[2][1]) / 2.))
    else:
        slot_anchor = origin
    anchor_lower, anchor_upper = _surface_pair(points, origin, apex,
                                               0.30)
    interior_anchor = [(anchor_lower[0] + anchor_upper[0]) / 2.,
                       (anchor_lower[1] + anchor_upper[1]) / 2., 0.]

    holes = []
    spar_index = {}
    if plan.spar_hole_center:
        center = transform(plan.spar_hole_center[:2])
        holes.append(dict(center=point3(center),
                          radius_cm=spar_diameter_mm / 20.))
        spar_index = dict(spar_hole_index=0)
    if plan.pipe_hole_center:
        if pipe_diameter_mm is None:
            raise ValueError('アルミパイプ穴の直径が指定されていません。')
        center = transform(plan.pipe_hole_center[:2])
        spar_index['pipe_hole_index'] = len(holes)
        holes.append(dict(center=point3(center),
                          radius_cm=pipe_diameter_mm / 20.))

    master = dict(
        schema_version=1, units='cm', name=name,
        source=dict(kind='dat', dat_file=(Path(str(dat_name).replace('\\','/')).name if dat_name else dat_name), chord_mm=chord_mm,
                    angle_of_attack_deg=plan.angle_of_attack_deg),
        tolerance_cm=TOLERANCE_CM,
        inner_outline=dict(
            segments=segments,
            interior_anchor=interior_anchor,
            connection_anchors=[point3(stringer_upper),
                                point3(stringer_lower),
                                point3(apex), point3(slot_anchor)],
        ),
        guides=dict(
            chord=dict(start=point3(origin), end=[chord_span, 0., 0.]),
            horizontal=dict(start=point3(origin),
                            end=[0.8 * chord_span, 0., 0.]),
            stringer=dict(start=point3(stringer_upper),
                          end=point3(stringer_lower)),
            trailing=dict(start=point3(endpoint_start),
                          end=point3(endpoint_end)),
        ),
        original_holes=holes,
        **spar_index,
    )
    if straightened_mm is not None:
        master['source']['trailing_straightened_deviation_mm'] = \
            round(straightened_mm, 3)
    if plan.offset_points:
        # The outer (design) outline is kept alongside, as in the
        # original sketch: it is the frame the offset outline was
        # derived from.
        master['outer_outline'] = dict(segments=segments_of(main_loop))
    if plan.leading_edge_links:
        # The leading-edge slot's wall extensions to the outer
        # frame (the companion tool Issue #38).
        master['leading_edge_links'] = [
            dict(start=point3(transform(a[:2])),
                 end=point3(transform(b[:2])))
            for a, b in plan.leading_edge_links]
    # Step links connect the outer and inner outlines at each
    # offset step (the companion tool Issue #35, near image since
    # its Issue #40); at the trailing edge the plan already
    # carries the step-extension links (Issue #87 there and here).
    if plan.offset_step_links:
        master['step_links'] = [
            dict(start=point3(transform(a[:2])),
                 end=point3(transform(b[:2])))
            for a, b in plan.offset_step_links]
    return master
