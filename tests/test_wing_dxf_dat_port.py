"""Tests for the companion tool geometry port (Issue #80)."""

from dataclasses import replace
import math
from pathlib import Path
import tempfile
import unittest

from wing_dxf.csv_batch import parse_batch_csv
from wing_dxf.dat_geometry import parse_dat, read_dat
from wing_dxf.dat_master import DatMasterSettings
from wing_dxf.dat_port import (master_from_plan, master_name, plan_from_row,
                               plan_from_settings)
from wing_dxf.export import export_wings, is_batch_csv
from wing_dxf.master_dxf import read_records
from wing_dxf.geometry import plan_parts, plan_support, read_wing

from tests.example_settings import (
    batch_fallback, example_balsa, example_design, example_kwargs,
    example_nesting)


def surfaces_of(settings):
    """Stringer surfaces of the settings, as export passes them."""
    if not settings.stringer_enabled:
        return ()
    return (settings.stringer1_surface, settings.stringer2_surface,
            settings.stringer3_surface)

EXAMPLES = Path(__file__).resolve().parents[1] / 'wing_dxf' / 'examples'

BATCH_TEXT = (
    'DATファイル,仕上がり翼弦長（mm）,迎角（deg）,桁穴位置,桁穴直径（mm）,翼番号,マスター番号\n'
    'naca3418.dat,620,-2.5,,42,デモ,7\n'
    'naca3418.dat,605,-2.5,,42,デモ,8\n'
    '# 共通設定（全行に適用）,値\n'
    '固定,1\n桁穴,1\nストリンガー,1\nオフセット,1\n'
)


def build(row, settings=None):
    settings = settings or example_design()
    data = parse_dat(read_dat(EXAMPLES / 'naca3418.dat'))
    plan = plan_from_row(data, row,
                         trailing_distance_mm=settings.trailing_distance_mm)
    return master_from_plan(
        master_name(row.wing_no, row.master_no), plan,
        spar_diameter_mm=row.spar_hole_diameter_cm * 10.,
        stringer_surfaces=tuple(row.stringer_surfaces or ()),
        trailing_distance_mm=settings.trailing_distance_mm,
        dat_name=row.dat_file, chord_mm=row.target_chord_cm * 10.,
        pipe_diameter_mm=(row.pipe_hole_diameter_cm * 10.
                          if row.pipe_hole_diameter_cm is not None
                          else None))


class BatchMasterTests(unittest.TestCase):
    def test_batch_layout_rows_become_masters(self):
        rows = parse_batch_csv(BATCH_TEXT, fallback=batch_fallback())
        self.assertEqual(len(rows), 2)
        master = build(rows[0])
        self.assertEqual(master['name'], 'デモ番翼-7マスター')
        self.assertEqual(master['source']['angle_of_attack_deg'], -2.5)
        chord = master['guides']['chord']
        self.assertEqual(chord['start'], [0., 0., 0.])
        # The chord guide joins the OUTER outline's leading and
        # trailing points (the companion tool definition), so it
        # spans the full target chord on the axis, even though the
        # inner outline's apex is inset from it.
        self.assertAlmostEqual(chord['end'][0], 62.0, delta=0.01)
        self.assertAlmostEqual(chord['end'][1], 0., delta=1e-9)
        hole = master['original_holes'][0]
        self.assertAlmostEqual(hole['center'][0], 25.44, delta=0.01)
        self.assertAlmostEqual(hole['radius_cm'], 2.1, places=9)
        self.assertGreater(len(master['inner_outline']['segments']), 140)
        self.assertNotIn('offset_outline', master)
        self.assertGreater(
            len(master['outer_outline']['segments']), 150)

    def test_second_row_chord(self):
        master = build(parse_batch_csv(BATCH_TEXT, fallback=batch_fallback())[1])
        self.assertAlmostEqual(master['guides']['chord']['end'][0],
                               60.5, delta=0.01)

    def test_common_first_layout_with_header(self):
        # the companion tool v1.29.2 template: the common-settings
        # block (with its 「設定名,値」 header) comes first and the
        # per-rib table last.
        text = (
            '設定名,値\n'
            '固定,1\n桁穴,1\nストリンガー,1\nオフセット,1\n'
            'DATファイル,仕上がり翼弦長（mm）,迎角（deg）,桁穴位置,'
            '桁穴直径（mm）,翼番号,マスター番号\n'
            'naca3418.dat,620,-2.5,,42,デモ,7\n'
            'naca3418.dat,605,-2.5,,42,デモ,8\n')
        rows = parse_batch_csv(text, fallback=batch_fallback())
        reference = parse_batch_csv(BATCH_TEXT, fallback=batch_fallback())
        self.assertEqual(len(rows), len(reference))
        for row, ref in zip(rows, reference):
            self.assertEqual(row.target_chord_cm, ref.target_chord_cm)
            self.assertEqual(row.stringer_ratios, ref.stringer_ratios)
            self.assertEqual(row.outline_offset_base_cm,
                             ref.outline_offset_base_cm)

    def test_per_row_common_setting(self):
        # the companion tool v1.30.0: every common setting may be a
        # table column; a cell wins over the common value and an
        # empty cell falls back to it.  Duplicated columns error.
        text = (
            '設定名,値\n'
            'ストリンガー位置3,0.84\n'
            'DATファイル,仕上がり翼弦長（mm）,ストリンガー位置3,'
            'アルミパイプ穴,翼番号,マスター番号\n'
            'naca3418.dat,620,0.79,1,デモ,7\n'
            'naca3418.dat,605,,0,デモ,8\n')
        rows = parse_batch_csv(text, fallback=batch_fallback())
        self.assertAlmostEqual(rows[0].stringer_ratios[2], 0.79)
        self.assertAlmostEqual(rows[1].stringer_ratios[2], 0.84)
        self.assertIsNotNone(rows[0].pipe_hole_offset_cm)
        self.assertIsNone(rows[1].pipe_hole_offset_cm)
        duplicated = (
            'DATファイル,仕上がり翼弦長（mm）,迎角（deg）,迎角（deg）\n'
            'naca3418.dat,620,-2.5,-2.5\n')
        with self.assertRaises(Exception):
            parse_batch_csv(duplicated, fallback=batch_fallback())

    def test_batch_detection_and_cp932(self):
        self.assertTrue(is_batch_csv(BATCH_TEXT.encode('utf-8')))
        self.assertTrue(is_batch_csv(BATCH_TEXT.encode('cp932')))
        self.assertFalse(is_batch_csv(
            'rib,dat,chord_mm\nデモ番翼-7リブ,a.dat,620\n'.encode('utf-8')))
        rows = parse_batch_csv(BATCH_TEXT.encode('cp932').decode('cp932'),
                            fallback=batch_fallback())
        self.assertEqual(rows[0].wing_no, 'デモ')

    def test_export_batch_csv(self):
        text = (
            'DATファイル,仕上がり翼弦長（mm）,迎角（deg）,桁穴位置,桁穴直径（mm）,翼番号,マスター番号\n'
            'naca3418.dat,620,-2.5,,42,デモ,7\n'
            '# 共通設定（全行に適用）,値\n'
            '固定,1\n桁穴,1\nストリンガー,1\nオフセット,1\n'
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'batch.csv').write_text(text, encoding='utf-8')
            (root / 'naca3418.dat').write_bytes(
                (EXAMPLES / 'naca3418.dat').read_bytes())
            destination, wings, errors = export_wings(
                [root / 'batch.csv'], root / 'out',
                **example_kwargs(nesting_settings=None))
            self.assertEqual(errors, [])
            self.assertEqual([wing['name'] for wing in wings],
                             ['デモ番翼-7マスター'])
            self.assertIn('generated_master', wings[0])
            self.assertEqual(
                {output['kind'] for output in wings[0]['outputs']},
                {'balsa', 'triangle', 'cnc'})
            master_dxf = destination / wings[0]['master_dxf']['path']
            self.assertTrue(master_dxf.is_file())
            # Issue #88: the master DXF follows the companion tool's
            # drawing rules -- closed LWPOLYLINE outlines, notch and
            # construction LINEs, stringer-mark POINTs, all on
            # layer 0, in the plan frame.
            records = read_records(master_dxf.read_bytes())
            layers = {record['layer'] for record in records}
            self.assertEqual(layers, {'0'})
            from collections import Counter
            self.assertEqual(
                Counter(record['type'] for record in records),
                {'LWPOLYLINE': 2, 'LINE': 27, 'POINT': 4,
                 'CIRCLE': 2})
            for record in records:
                if record['type'] == 'LWPOLYLINE':
                    self.assertTrue(record['closed'])
            # Trailing straightening is implemented on the offset
            # outline: 62 mm straights and 2.4 mm steps at its
            # trailing end.
            offset = records[1]['points']
            lengths = [math.dist(a[:2], b[:2]) for a, b in
                       zip(offset, offset[1:] + offset[:1])]
            self.assertEqual(
                sum(1 for length in lengths
                    if abs(length - 62.) < 1e-6), 2)
            self.assertGreaterEqual(
                sum(1 for length in lengths
                    if abs(length - 2.4) < 1e-6), 2)
            circles = [record for record in records
                       if record['type'] == 'CIRCLE']
            # Spar hole and the default-on aluminium-pipe hole.
            self.assertEqual(len(circles), 2)
            self.assertEqual(sorted(c['radius'] for c in circles),
                             [9.0, 21.0])


class SettingsMasterTests(unittest.TestCase):
    def setUp(self):
        self.data = parse_dat(read_dat(EXAMPLES / 'naca3418.dat'))

    def build(self, settings, name='デモ番翼-7マスター'):
        plan = plan_from_settings(self.data, 62., settings)
        return master_from_plan(
            name, plan, spar_diameter_mm=settings.spar_diameter_mm,
            stringer_surfaces=surfaces_of(settings),
            trailing_distance_mm=settings.trailing_distance_mm,
            dat_name='naca3418.dat', chord_mm=620.,
            pipe_diameter_mm=(settings.pipe_diameter_mm
                              if settings.pipe_enabled else None))

    def test_example_settings_carry_notches_offset_and_pipeline(self):
        master = self.build(example_design())
        self.assertNotIn('offset_outline', master)
        self.assertIn('outer_outline', master)
        # Issue #84: the inner outline IS the offset outline (the
        # notches are processed on it), so the stringer guide
        # endpoints lie on it (they are midpoints of its notch
        # bottom-edge segments).
        loop = [tuple(s['start'][:2])
                for s in master['inner_outline']['segments']]

        def polyline_distance(point):
            best = math.inf
            for a, b in zip(loop, loop[1:] + loop[:1]):
                vx, vy = b[0] - a[0], b[1] - a[1]
                scale = vx * vx + vy * vy
                t = (0. if scale == 0. else max(0., min(1., (
                    (point[0] - a[0]) * vx + (point[1] - a[1]) * vy)
                    / scale)))
                best = min(best, math.dist(
                    point, (a[0] + t * vx, a[1] + t * vy)))
            return best

        for key in ('start', 'end'):
            point = tuple(master['guides']['stringer'][key][:2])
            self.assertLess(polyline_distance(point), 1e-9)
        parts = plan_parts(read_wing(master, example_balsa()), None)
        self.assertEqual({part.kind for part in parts},
                         {'balsa', 'triangle', 'cnc'})

    def test_step_links_and_notch_detours(self):
        # the companion tool v1.29.0: the plan no longer cuts the
        # notches into the target outline, and each offset step
        # carries a link joining the outer and inner outlines.
        # The master splices the notch detours back into the inner
        # outline and keeps the links.  Since the companion tool
        # v1.32.0 the stringer links run to the step's near image
        # (base offset, 0.24 cm) and the trailing
        # connection is the extension of the trailing step itself
        # also 0.24 cm, collinear with the step.
        master = self.build(example_design())
        links = master['step_links']
        self.assertEqual(len(links), 4)
        for link in links:
            self.assertAlmostEqual(
                math.dist(link['start'][:2], link['end'][:2]),
                0.24, delta=1e-3)
        guide = master['guides']['trailing']
        for key in ('start', 'end'):
            endpoint = tuple(guide[key][:2])
            # The step surface point is the inner-outline vertex
            # one step (0.24 cm) from the guide endpoint.
            loop = [tuple(segment['start'][:2]) for segment
                    in master['inner_outline']['segments']]
            surface = min(loop, key=lambda point: abs(
                math.dist(point, endpoint) - 0.24))
            self.assertAlmostEqual(math.dist(surface, endpoint),
                                   0.24, delta=1e-9)
            link = min(links, key=lambda item: math.dist(
                item['end'][:2], surface))
            self.assertAlmostEqual(
                math.dist(link['end'][:2], surface), 0.,
                delta=1e-9)
            # Collinear with the step: endpoint, surface point and
            # the link's outer end on one line.
            outer = tuple(link['start'][:2])
            cross = ((surface[0] - endpoint[0])
                     * (outer[1] - endpoint[1])
                     - (surface[1] - endpoint[1])
                     * (outer[0] - endpoint[0]))
            self.assertAlmostEqual(cross, 0., delta=1e-9)
        bottoms = [segment for segment
                   in master['inner_outline']['segments']
                   if abs(math.dist(segment['start'][:2],
                                    segment['end'][:2]) - 0.8) < 1e-6]
        self.assertGreaterEqual(len(bottoms), 4)

    def test_stringer_disabled_removes_notches(self):
        # Plan-level the companion tool semantics: since v1.29.0 the
        # notches (and since v1.31.0 the leading-edge slot) are not
        # cut into either outline; the plan carries their corner
        # quadruples.  The stringer switch therefore changes the
        # offset outline only through the step-boundary position
        # (arc-based with notches, ratio-based without) and leaves
        # the main outline untouched.  (Master conversion itself
        # requires the both-surfaces notch; see the guide tests.)
        with_offset = plan_from_settings(self.data, 62.,
                                         example_design())
        plain_offset = plan_from_settings(
            self.data, 62., example_design(stringer_enabled=False))
        self.assertNotEqual(with_offset.offset_points,
                            plain_offset.offset_points)
        self.assertEqual(with_offset.points, plain_offset.points)
        no_offset = plan_from_settings(
            self.data, 62., example_design(offset_enabled=False))
        plain_no_offset = plan_from_settings(
            self.data, 62., example_design(
                offset_enabled=False, stringer_enabled=False))
        self.assertEqual(no_offset.points, plain_no_offset.points)
        self.assertTrue(no_offset.stringer_notches)
        self.assertTrue(no_offset.leading_edge_notch)
        self.assertFalse(plain_no_offset.stringer_notches)
        self.assertFalse(plain_no_offset.leading_edge_notch)

    def test_stringer_guide_joins_the_both_notch_marks(self):
        # Issue #84: the guide is defined by the notch, as in the
        # measured masters.  With the default surfaces the jobs run
        # position 1 lower, position 2 upper, position 2 lower,
        # position 3 upper, so the guide joins the bottom-edge
        # midpoints of notch quads 1 and 2 (cut into the offset
        # outline), at the 47% station.
        settings = example_design()
        plan = plan_from_settings(self.data, 62., settings)
        master = self.build(settings)
        leading, trailing = plan.chord_line[0], plan.chord_line[1]
        vector = (trailing[0] - leading[0], trailing[1] - leading[1])
        length = math.hypot(*vector)
        cos_a, sin_a = vector[0] / length, vector[1] / length

        def expected(point):
            return ((point[0] - leading[0]) * cos_a
                    + (point[1] - leading[1]) * sin_a,
                    -(point[0] - leading[0]) * sin_a
                    + (point[1] - leading[1]) * cos_a)

        guide = master['guides']['stringer']
        for key, quad in (('start', plan.stringer_notches[1]),
                          ('end', plan.stringer_notches[2])):
            bottom = ((quad[1][0] + quad[2][0]) / 2,
                      (quad[1][1] + quad[2][1]) / 2)
            want = expected(bottom)
            self.assertAlmostEqual(guide[key][0], want[0], delta=1e-9)
            self.assertAlmostEqual(guide[key][1], want[1], delta=1e-9)
        middle = ((guide['start'][0] + guide['end'][0]) / 2,
                  (guide['start'][1] + guide['end'][1]) / 2)
        span = master['guides']['chord']['end'][0]
        # The midpoint station is measured along the inner
        # (offset) chord; the bottom-edge midpoints project about
        # the notch ratio (inset along the surface).
        self.assertAlmostEqual(middle[0] / span, 0.47, delta=0.02)
        anchors = master['inner_outline']['connection_anchors']
        self.assertEqual(anchors[0], guide['start'])
        self.assertEqual(anchors[1], guide['end'])

    def test_master_requires_a_both_stringer_notch(self):
        with self.assertRaises(ValueError):
            self.build(example_design(stringer_enabled=False))
        with self.assertRaises(ValueError):
            self.build(example_design(stringer2_surface='upper'))

    def test_support_strip_covers_the_stringer_notch(self):
        # The reinforcement balsa planned from the guide must lie
        # over the notch: the upper guide endpoint (the midpoint of
        # the notch's bottom edge, on the inner outline) falls
        # inside the strip polygon or on its boundary.
        master = self.build(example_design())
        support = plan_support(read_wing(master, example_balsa()))
        mark = master['guides']['stringer']['start'][:2]
        loop = [tuple(point[:2]) for point in support.outline]
        inside = False
        x, y = mark
        for (x1, y1), (x2, y2) in zip(loop, loop[1:] + loop[:1]):
            if (y1 > y) != (y2 > y) and \
                    x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                inside = not inside
        def segment_distance(a, b):
            vx, vy = b[0] - a[0], b[1] - a[1]
            t = max(0., min(1., ((x - a[0]) * vx + (y - a[1]) * vy)
                            / (vx * vx + vy * vy)))
            return math.dist(mark, (a[0] + t * vx, a[1] + t * vy))

        nearest = min(segment_distance(a, b)
                      for a, b in zip(loop, loop[1:] + loop[:1]))
        self.assertTrue(inside or nearest < 0.05)

    def test_master_outline_matches_transformed_plan(self):
        # Every offset-plan vertex ahead of the trailing-guide zone
        # must survive the conversion unchanged (rigid transform
        # only): the inner outline is the plan's offset outline.
        # Vertices inside a notch or leading-edge-slot opening span
        # are replaced by the spliced detour and are exempt.
        settings = example_design()
        plan = plan_from_settings(self.data, 62., settings)
        master = self.build(settings)
        leading = plan.chord_line[0]
        trailing = plan.chord_line[1]
        vector = (trailing[0] - leading[0], trailing[1] - leading[1])
        length = math.hypot(*vector)
        cos_a, sin_a = vector[0] / length, vector[1] / length
        vertices = {tuple(segment['start'][:2])
                    for segment in master['inner_outline']['segments']}

        def moved_of(point):
            return ((point[0] - leading[0]) * cos_a
                    + (point[1] - leading[1]) * sin_a,
                    -(point[0] - leading[0]) * sin_a
                    + (point[1] - leading[1]) * cos_a)

        # Opening spans are exempted by bounding box: the chain
        # arc inside an opening (notably the leading-edge curve)
        # bulges away from the opening chord, so a point-on-chord
        # test would miss the dropped vertices.
        boxes = []
        quads = list(plan.stringer_notches)
        if plan.leading_edge_notch:
            quads.append(plan.leading_edge_notch)
        for quad in quads:
            corners = [moved_of(corner[:2]) for corner in quad]
            boxes.append((min(c[0] for c in corners) - 0.05,
                          max(c[0] for c in corners) + 0.05,
                          min(c[1] for c in corners) - 0.05,
                          max(c[1] for c in corners) + 0.05))

        def in_opening(point):
            return any(x0 <= point[0] <= x1 and y0 <= point[1] <= y1
                       for x0, x1, y0, y1 in boxes)

        checked = 0
        for point in plan.offset_points:
            moved = moved_of(point)
            if moved[0] > 0.8 * length or in_opening(moved):
                continue
            checked += 1
            self.assertTrue(
                any(abs(moved[0] - x) < 1e-9 and abs(moved[1] - y) < 1e-9
                    for x, y in vertices),
                f'plan vertex {moved} missing from the master outline')
        self.assertGreater(checked, 100)

    def test_offset_disabled(self):
        master = self.build(example_design(offset_enabled=False))
        self.assertNotIn('offset_outline', master)

    def _trailing_neighbours(self, master):
        """(surface-side neighbour, endpoint, apex) per guide endpoint.

        The apex is the inner outline's own trailing vertex: the one
        vertex neighbouring both guide endpoints after the runs to
        it are straightened.
        """
        segments = master['inner_outline']['segments']
        starts = [tuple(s['start'][:2]) for s in segments]
        guide = master['guides']['trailing']
        neighbour_sets = []
        for key in ('start', 'end'):
            endpoint = tuple(guide[key][:2])
            index = starts.index(endpoint)
            neighbour_sets.append(
                {starts[(index - 1) % len(starts)],
                 starts[(index + 1) % len(starts)]})
        apex = next(iter(neighbour_sets[0] & neighbour_sets[1]))
        found = []
        for key, neighbours in zip(('start', 'end'), neighbour_sets):
            endpoint = tuple(guide[key][:2])
            surface = next(iter(neighbours - {apex}))
            found.append((surface, endpoint, apex))
        return found

    def test_trailing_step_uses_the_offset_base(self):
        # With the offset on, each guide endpoint is stepped one base
        # offset (2.4 mm) inside the surface point, which itself sits
        # at sqrt(62**2 - 2.4**2) mm from the apex.
        master = self.build(example_design())
        for surface, endpoint, apex in self._trailing_neighbours(master):
            self.assertAlmostEqual(math.dist(endpoint, apex), 6.2,
                                   delta=1e-5)
            self.assertAlmostEqual(math.dist(surface, endpoint), 0.24,
                                   places=6)
            self.assertAlmostEqual(math.dist(surface, apex),
                                   math.sqrt(6.2 ** 2 - 0.24 ** 2), places=6)

    def test_no_trailing_step_without_the_offset(self):
        master = self.build(example_design(offset_enabled=False))
        for surface, endpoint, apex in self._trailing_neighbours(master):
            self.assertAlmostEqual(math.dist(endpoint, apex), 6.2,
                                   delta=1e-5)
            self.assertGreater(math.dist(surface, apex), 6.2)

    def test_spar_disabled(self):
        master = self.build(example_design(spar_enabled=False))
        self.assertNotIn('spar_hole_index', master)
        # The default-on pipe hole remains.
        self.assertEqual(len(master['original_holes']), 1)
        self.assertEqual(master['pipe_hole_index'], 0)
        hole = master['original_holes'][0]
        # Fixed-axis offset from the leading-edge point (Issue
        # #90); in the canonical frame the centre sits within the
        # airfoil's chord tilt of (19.5, -1.0).
        self.assertAlmostEqual(hole['center'][0], 19.47, delta=0.01)
        self.assertAlmostEqual(hole['radius_cm'], 0.9, delta=1e-9)

    def test_pipe_hole_and_leading_edge_links(self):
        # Pipe hole at the leading-edge point plus fixed-axis
        # x 195 mm / y -10 mm, diameter 18 mm,
        # default on; the leading-edge slot carries two wall-extension
        # links to the outer frame and its detour is spliced into
        # the inner outline (slot anchor on the outline).
        master = self.build(example_design())
        self.assertEqual(master['pipe_hole_index'], 1)
        hole = master['original_holes'][1]
        self.assertAlmostEqual(hole['center'][0], 19.47, delta=0.01)
        self.assertAlmostEqual(hole['center'][1], -1.41, delta=0.01)
        self.assertAlmostEqual(hole['radius_cm'], 0.9, delta=1e-9)
        self.assertEqual(len(master['leading_edge_links']), 2)
        anchor = master['inner_outline']['connection_anchors'][3][:2]
        loop = [tuple(segment['start'][:2])
                for segment in master['inner_outline']['segments']]
        best = min(
            math.dist(anchor, (a[0] + max(0., min(1., (
                (anchor[0] - a[0]) * (b[0] - a[0])
                + (anchor[1] - a[1]) * (b[1] - a[1]))
                / ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2)))
                * (b[0] - a[0]),
                a[1] + max(0., min(1., (
                (anchor[0] - a[0]) * (b[0] - a[0])
                + (anchor[1] - a[1]) * (b[1] - a[1]))
                / ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2)))
                * (b[1] - a[1])))
            for a, b in zip(loop, loop[1:] + loop[:1]))
        self.assertLess(best, 1e-9)
        off = self.build(example_design(pipe_enabled=False))
        self.assertNotIn('pipe_hole_index', off)
        self.assertEqual(len(off['original_holes']), 1)

    def test_pipe_hole_y_adjustment_and_unification(self):
        # the companion tool v1.34.0/v1.35.0 (Issue #90): a pipe
        # hole intersecting the airfoil is moved in y (x fixed)
        # until it clears, and one wing's ribs share one y offset.
        from wing_dxf.dat_geometry import unified_pipe_hole_y
        from wing_dxf.dat_port import PLAN_TOLERANCE_CM
        data = parse_dat(read_dat(EXAMPLES / 'naca3418.dat'))
        settings = example_design(pipe_offset_y_mm=80.0)
        plan = plan_from_settings(data, 62., settings)
        self.assertNotEqual(plan.pipe_hole_offset_cm[1], 8.0)
        self.assertTrue(any('yオフセット' in warning
                            for warning in plan.warnings))
        entries = [(plan, 8.0, 0.9)]
        unified = unified_pipe_hole_y(entries, PLAN_TOLERANCE_CM)
        self.assertAlmostEqual(unified, plan.pipe_hole_offset_cm[1],
                               delta=1e-6)

    def test_angle_of_attack_recorded_and_frame_canonical(self):
        master = self.build(example_design(angle_of_attack_deg=-7.0))
        self.assertEqual(master['source']['angle_of_attack_deg'], -7.0)
        self.assertAlmostEqual(master['guides']['chord']['end'][1], 0.,
                               delta=1e-9)

    def test_settings_validation(self):
        with self.assertRaises(ValueError):
            example_design(angle_of_attack_deg=90.0)
        with self.assertRaises(ValueError):
            example_design(stringer1_surface='side')
        with self.assertRaises(ValueError):
            example_design(closure_mode='round')
        with self.assertRaises(ValueError):
            example_design(offset_base_mm=0)


class DirectDatTests(unittest.TestCase):
    def test_export_dat_with_default_numbers(self):
        settings = example_design(default_wing_no='デモ',
                                     default_master_no='7')
        with tempfile.TemporaryDirectory() as directory:
            destination, wings, errors = export_wings(
                [EXAMPLES / 'naca3418.dat'], Path(directory) / 'out',
                balsa_settings=example_balsa(), dat_settings=settings)
            self.assertEqual(errors, [])
            self.assertEqual([wing['name'] for wing in wings],
                             ['デモ番翼-7マスター'])

    def test_export_dat_without_numbers_is_an_error(self):
        with tempfile.TemporaryDirectory() as directory:
            destination, wings, errors = export_wings(
                [EXAMPLES / 'naca3418.dat'], Path(directory) / 'out',
                **example_kwargs(nesting_settings=None))
            self.assertEqual(wings, [])
            self.assertIn('翼番号とマスター番号', errors[0]['message'])


class MasterNameTests(unittest.TestCase):
    def test_both_numbers(self):
        self.assertEqual(master_name('デモ', '3'), 'デモ番翼-3マスター')
        self.assertEqual(master_name('0', '12'), '0番翼-12マスター')

    def test_missing_numbers(self):
        with self.assertRaises(ValueError):
            master_name('', '')
        with self.assertRaises(ValueError):
            master_name('デモ', '')


if __name__ == '__main__':
    unittest.main()
