"""Sheet nesting for one wing's balsa parts (Issue #82).

Packs the support-balsa and triangle-balsa parts of one wing onto
rectangular sheets of a configured size with a configured gap, and
returns the placed parts sheet by sheet.  Pure geometry: the DXF
assembly lives in export.py.  A part that fits on no sheet orientation
is an error, never silently dropped.

Tapered parts (the triangle balsa, whose outline fills less than
three quarters of its bounding box) are packed in columns that
alternate a 180-degree flip, so the wide end of one column faces the
narrow end of the next; the column pitch is solved from the actual
outline distance, not the bounding boxes, and every sheet is verified
against the real outlines before returning.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

TOLERANCE_CM = 1e-9
MAX_SCAN_ATTEMPTS = 8


@dataclass(frozen=True)
class NestingSettings:
    """Sheet-nesting settings; no built-in defaults.

    Every field starts unspecified (None).  ``emit=False`` is an
    explicit "no nesting" choice and needs no dimensions; with
    ``emit=True`` the board size, gap and quantity are all required.
    """

    emit: bool = None
    board_width_mm: float = None
    board_length_mm: float = None
    gap_mm: float = None
    triangle_quantity: int = None

    def missing_fields(self):
        if self.emit is None:
            return ['emit']
        if not self.emit:
            return []
        return [name for name in ('board_width_mm', 'board_length_mm',
                                  'gap_mm', 'triangle_quantity')
                if getattr(self, name) is None]

    def require_complete(self, label='板取りの処理設定'):
        missing = self.missing_fields()
        if missing:
            raise ValueError(
                f'{label}が未指定です。不足項目: '
                + '、'.join(f'nesting.{name}' for name in missing)
                + '。処理設定JSONまたは設定画面で全項目を'
                  '指定してください。')
        return self

    def __post_init__(self):
        if self.emit is not None and type(self.emit) is not bool:
            raise ValueError('板取りの出力はtrue/falseで指定してください。')
        for value, label in ((self.board_width_mm, '板幅'),
                             (self.board_length_mm, '板長さ'),
                             (self.gap_mm, '部品間隔')):
            if value is None:
                continue
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(f'{label}は有限の数値で指定してください。')
        if ((self.board_width_mm is not None and self.board_width_mm <= 0)
                or (self.board_length_mm is not None
                    and self.board_length_mm <= 0)):
            raise ValueError('板幅と板長さは正の数で指定してください。')
        if self.gap_mm is not None and self.gap_mm < 1.5:
            raise ValueError('部品間隔は1.5 mm以上で指定してください。')
        if self.triangle_quantity is not None and (
                type(self.triangle_quantity) is not int
                or self.triangle_quantity < 1):
            raise ValueError('三角バルサの個数は1以上の整数で指定してください。')

    def to_dict(self):
        return dict(emit=self.emit, board_width_mm=self.board_width_mm,
                    board_length_mm=self.board_length_mm, gap_mm=self.gap_mm,
                    triangle_quantity=self.triangle_quantity)

    @classmethod
    def from_dict(cls, value=None):
        if value is None:
            return cls()
        if not isinstance(value, dict) or set(value) - {
                'emit', 'board_width_mm', 'board_length_mm', 'gap_mm',
                'triangle_quantity'}:
            raise ValueError('板取りの設定形式が不正です。')
        return cls(**value)


def _bbox(points):
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return min(xs), min(ys), max(xs), max(ys)


def _transform(part, cos_t, sin_t, dx, dy):
    def move(point):
        x, y, z = point
        return [x * cos_t - y * sin_t + dx, x * sin_t + y * cos_t + dy, z]
    return replace(
        part,
        outline=[move(point) for point in part.outline],
        holes=[dict(hole, center=move(hole['center'])) for hole in part.holes],
        cutouts=[[move(point) for point in loop] for loop in part.cutouts],
        marking=[(move(a), move(b)) for a, b in part.marking])


def translate_part(part, dx, dy):
    return _transform(part, 1.0, 0.0, dx, dy)


def _strip_rotation(part):
    """Rotation standing the longest outline segment vertical."""
    points = part.outline
    best_length, best_angle = -1.0, 0.0
    for a, b in zip(points, points[1:] + points[:1]):
        length = math.dist(a[:2], b[:2])
        if length > best_length:
            best_length, best_angle = length, math.atan2(b[1] - a[1], b[0] - a[0])
    theta = math.pi / 2 - best_angle
    return math.cos(theta), math.sin(theta)


def _orient(part, usable_w, usable_l):
    """Pick the fitting orientation with the narrowest bounding box.

    Right-angle rotations are preferred: they keep parts axis-aligned,
    which the alternating-column packing relies on.  The strip
    normalization (longest segment vertical) is only a fallback for a
    part no right-angle orientation can fit.
    """
    best = None
    for cos_t, sin_t in [(1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0)]:
        moved = _transform(part, cos_t, sin_t, 0.0, 0.0)
        x0, y0, x1, y1 = _bbox(moved.outline)
        width, height = x1 - x0, y1 - y0
        if width <= usable_w + TOLERANCE_CM and height <= usable_l + TOLERANCE_CM:
            key = (width, -height)
            if best is None or key < best[0]:
                best = (key, cos_t, sin_t, width, height)
    if best is not None:
        _, cos_t, sin_t, width, height = best
        return cos_t, sin_t, width, height
    cos_t, sin_t = _strip_rotation(part)
    moved = _transform(part, cos_t, sin_t, 0.0, 0.0)
    x0, y0, x1, y1 = _bbox(moved.outline)
    width, height = x1 - x0, y1 - y0
    if width <= usable_w + TOLERANCE_CM and height <= usable_l + TOLERANCE_CM:
        return cos_t, sin_t, width, height
    return None


def _outline_area(points):
    area = 0.0
    for a, b in zip(points, points[1:] + points[:1]):
        area += a[0] * b[1] - b[0] * a[1]
    return abs(area) / 2


def _segment_distance(p1, p2, p3, p4):
    def point_segment(point, a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        if dx == 0 and dy == 0:
            t = 0.0
        else:
            t = max(0.0, min(1.0, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy)
                             / (dx * dx + dy * dy)))
        return math.hypot(point[0] - (a[0] + t * dx), point[1] - (a[1] + t * dy))

    def orientation(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    o1 = orientation(p1, p2, p3)
    o2 = orientation(p1, p2, p4)
    o3 = orientation(p3, p4, p1)
    o4 = orientation(p3, p4, p2)
    if ((o1 > 0) != (o2 > 0)) and ((o3 > 0) != (o4 > 0)):
        return 0.0
    return min(point_segment(p1, p3, p4), point_segment(p2, p3, p4),
               point_segment(p3, p1, p2), point_segment(p4, p1, p2))


def _polygon_distance(a, b):
    """Minimum distance between two closed outlines (2D point lists)."""
    best = math.inf
    for i, p1 in enumerate(a):
        p2 = a[(i + 1) % len(a)]
        for j, p3 in enumerate(b):
            distance = _segment_distance(p1, p2, p3, b[(j + 1) % len(b)])
            if distance < best:
                best = distance
    return best


def _normalized_points(part, cos_t, sin_t):
    moved = _transform(part, cos_t, sin_t, 0.0, 0.0)
    x0, y0, _, _ = _bbox(moved.outline)
    return [[point[0] - x0, point[1] - y0] for point in moved.outline], x0, y0


def _verify_sheet(sheet, board_w, board_l, gap):
    """Bounds and gap check against the real outlines of one sheet."""
    entries = [(label, part, _bbox(part.outline)) for label, part in sheet]
    for label, _, (x0, y0, x1, y1) in entries:
        if (x0 < gap - 1e-7 or y0 < gap - 1e-7
                or x1 > board_w - gap + 1e-7 or y1 > board_l - gap + 1e-7):
            raise ValueError(f'{label} の部品が板の内側に収まっていません。')
    for index, (label_a, part_a, a) in enumerate(entries):
        for label_b, part_b, b in entries[index + 1:]:
            separated = (a[2] + gap - 1e-7 <= b[0] or b[2] + gap - 1e-7 <= a[0]
                         or a[3] + gap - 1e-7 <= b[1] or b[3] + gap - 1e-7 <= a[1])
            if separated:
                continue
            points_a = [[p[0], p[1]] for p in part_a.outline]
            points_b = [[p[0], p[1]] for p in part_b.outline]
            if _polygon_distance(points_a, points_b) < gap - 1e-7:
                raise ValueError(f'{label_a} と {label_b} の間隔が不足しています。')


def _pack_columns(entries, board_w, board_l, gap, usable_w, usable_l):
    """Plain bounding-box column packing (near-rectangular parts)."""
    sheets = []
    sheet = []
    x = y = gap
    column_width = 0.0
    for entry in entries:
        index, label, part, cos_t, sin_t, width, height = entry
        if sheet and y + height > gap + usable_l + TOLERANCE_CM:
            x += column_width + gap
            y = gap
            column_width = 0.0
        if sheet and x + width > gap + usable_w + TOLERANCE_CM:
            sheets.append(sheet)
            sheet = []
            x = y = gap
            column_width = 0.0
        _, x0, y0 = _normalized_points(part, cos_t, sin_t)
        sheet.append((index, label, _transform(part, cos_t, sin_t, x - x0, y - y0)))
        y += height + gap
        column_width = max(column_width, width)
    if sheet:
        sheets.append(sheet)
    return sheets


def _column_pitch(previous, roster_polygons, gap, upper):
    """Smallest group x for a roster keeping the gap to the last column.

    ``previous`` holds the placed outline polygons of the previous
    column; ``roster_polygons`` the candidate column's polygons with
    their x still at zero.  The bounding-box pitch ``upper`` is always
    feasible, so the binary search has a sound end point.
    """
    def feasible(dx):
        for placed in previous:
            placed_box = _bbox(placed)
            for polygon in roster_polygons:
                box = _bbox([[p[0] + dx, p[1]] for p in polygon])
                if (box[2] + gap - 1e-7 <= placed_box[0]
                        or placed_box[2] + gap - 1e-7 <= box[0]
                        or box[3] + gap - 1e-7 <= placed_box[1]
                        or placed_box[3] + gap - 1e-7 <= box[1]):
                    continue
                shifted = [[p[0] + dx, p[1]] for p in polygon]
                if _polygon_distance(placed, shifted) < gap - 1e-9:
                    return False
        return True

    low, high = 0.0, upper
    for _ in range(40):
        middle = (low + high) / 2
        if feasible(middle):
            high = middle
        else:
            low = middle
    return high


def _pack_tapered(entries, board_w, board_l, gap, usable_w, usable_l,
                  start_flip=False):
    """Alternating-flip column packing for tapered parts.

    Columns are filled by length first (rosters).  Each new column on a
    sheet flips its parts 180 degrees relative to the previous column
    and is slid towards it until the outlines are exactly one gap
    apart, which packs tapered parts tighter than their bounding boxes.
    """
    rosters = []
    roster = []
    roster_length = 0.0
    for entry in entries:
        height = entry[6]
        extra = height if not roster else height + gap
        if roster and roster_length + extra > usable_l + TOLERANCE_CM:
            rosters.append(roster)
            roster, roster_length = [], 0.0
            extra = height
        roster.append(entry)
        roster_length += extra
    if roster:
        rosters.append(roster)

    def build(roster, flip):
        """(placed entries, polygons at x=0, width) for one column."""
        placed = []
        polygons = []
        y = gap
        for index, label, part, cos_t, sin_t, width, height in roster:
            if flip:
                cos_t, sin_t = -cos_t, -sin_t
            points, x0, y0 = _normalized_points(part, cos_t, sin_t)
            placed.append((index, label,
                           _transform(part, cos_t, sin_t, -x0, y - y0)))
            polygons.append([[p[0], p[1] + y] for p in points])
            y += height + gap
        width = max(_bbox(polygon)[2] for polygon in polygons)
        return placed, polygons, width

    sheets = []
    sheet = []
    previous_polygons = []
    previous_right = gap
    flip = start_flip
    for roster in rosters:
        placed, polygons, roster_width = build(roster, flip)
        if not sheet:
            x = gap
        else:
            x = _column_pitch(previous_polygons, polygons, gap,
                              previous_right + gap)
            if x + roster_width > board_w - gap + TOLERANCE_CM:
                sheets.append(sheet)
                sheet, previous_polygons = [], []
                x = gap
                if flip != start_flip:
                    placed, polygons, roster_width = build(roster, start_flip)
                    flip = start_flip
        sheet.extend((index, label, translate_part(part, x, 0.0))
                     for index, label, part in placed)
        previous_polygons = [[[p[0] + x, p[1]] for p in polygon]
                             for polygon in polygons]
        previous_right = x + roster_width
        flip = not flip
    if sheet:
        sheets.append(sheet)
    return sheets


def _scan_positions(entry, placed, board_w, board_l, gap):
    """Search the band above a sheet's columns for a free spot.

    Column packing leaves wedge-shaped voids above the slanted tops of
    the columns; a part rotated to point into such a void often still
    fits.  Positions are scanned on a 2 mm grid from the top of the
    band downwards, lowest x first.  The band reaches 1.5 part heights
    below the tallest column top, which covers the shorter columns
    too (rosters are length-balanced, so column tops differ by less
    than one part height).  The bounding-box test is pure arithmetic;
    the outline is only shifted and measured for candidates that come
    within one gap of a placed part.
    """
    _, _, part, cos_t, sin_t, _, _ = entry
    if not placed:
        return None
    placed_data = [([[p[0], p[1]] for p in other.outline], _bbox(other.outline))
                   for _, _, other in placed]
    max_top = max(box[3] for _, box in placed_data)
    usable_right = board_w - gap
    usable_top = board_l - gap
    rotations = [(cos_t, sin_t), (-sin_t, cos_t), (-cos_t, -sin_t), (sin_t, -cos_t)]
    seen = set()
    for rot_cos, rot_sin in rotations:
        if (rot_cos, rot_sin) in seen:
            continue
        seen.add((rot_cos, rot_sin))
        points, x0, y0 = _normalized_points(part, rot_cos, rot_sin)
        width = max(p[0] for p in points)
        height = max(p[1] for p in points)
        if (width > usable_right - gap + TOLERANCE_CM
                or height > usable_top - gap + TOLERANCE_CM):
            continue
        step = 0.2
        y = usable_top - height
        y_low = max_top - 1.5 * height
        while y >= y_low - TOLERANCE_CM:
            x = gap
            while x <= usable_right - width + TOLERANCE_CM:
                close = []
                for other_points, other_box in placed_data:
                    if (x + width + gap - 1e-7 <= other_box[0]
                            or other_box[2] + gap - 1e-7 <= x
                            or y + height + gap - 1e-7 <= other_box[1]
                            or other_box[3] + gap - 1e-7 <= y):
                        continue
                    close.append(other_points)
                if not close:
                    return _transform(part, rot_cos, rot_sin, x - x0, y - y0)
                shifted = [[p[0] + x, p[1] + y] for p in points]
                if all(_polygon_distance(shifted, other) >= gap - 1e-9
                       for other in close):
                    return _transform(part, rot_cos, rot_sin, x - x0, y - y0)
                x += step
            y -= step
    return None


def _fill_voids(sheets, entries, board_w, board_l, gap):
    """Move parts from later sheets into voids on earlier sheets.

    A single pass in sheet order, capped at MAX_SCAN_ATTEMPTS searched
    placements per call: a failed scan is the expensive case, and the
    parts most likely to fit are tried first.
    """
    attempts = 0
    for later in range(1, len(sheets)):
        for candidate in list(sheets[later]):
            if attempts >= MAX_SCAN_ATTEMPTS:
                break
            attempts += 1
            entry = entries[candidate[0]]
            for earlier in range(later):
                placed_part = _scan_positions(entry, sheets[earlier],
                                              board_w, board_l, gap)
                if placed_part is not None:
                    sheets[earlier].append(
                        (candidate[0], candidate[1], placed_part))
                    sheets[later].remove(candidate)
                    break
    return [sheet for sheet in sheets if sheet]


def pack_parts(items, settings):
    """Pack (label, Part) items onto sheets; return (sheets, info).

    Sheets are lists of (label, placed Part) in sheet-local centimetre
    coordinates with the sheet corner at the origin.  Parts keep a gap
    of settings.gap_mm between each other and the sheet edges.  Raises
    ValueError when a part fits in no orientation, or when the placed
    outlines violate the gap (a construction invariant, checked against
    the real outlines before returning).
    """
    settings.require_complete()
    board_w = settings.board_width_mm / 10
    board_l = settings.board_length_mm / 10
    gap = settings.gap_mm / 10
    usable_w = board_w - 2 * gap
    usable_l = board_l - 2 * gap
    if usable_w <= 0 or usable_l <= 0:
        raise ValueError('部品間隔に対して板が小さすぎます。')
    entries = []
    tapered = []
    for index, (label, part) in enumerate(items):
        choice = _orient(part, usable_w, usable_l)
        if choice is None:
            raise ValueError(f'{label} の部品が板（{settings.board_width_mm}×'
                             f'{settings.board_length_mm} mm）に収まりません。')
        entries.append((index, label, part, *choice))
        moved = _transform(part, choice[0], choice[1], 0.0, 0.0)
        x0, y0, x1, y1 = _bbox(moved.outline)
        fill = _outline_area(moved.outline) / ((x1 - x0) * (y1 - y0))
        tapered.append(fill < 0.75)
    entries.sort(key=lambda entry: (-entry[6], entry[1]))
    if entries and all(tapered):
        # The kite-like outline is chiral: starting the alternation
        # with a flipped column can mesh tighter than starting plain.
        # Pack both phases and keep the denser one.
        plain = _pack_tapered(entries, board_w, board_l, gap, usable_w, usable_l)
        flipped = _pack_tapered(entries, board_w, board_l, gap, usable_w,
                                usable_l, start_flip=True)
        def score(candidate):
            return (len(candidate), -len(candidate[0]) if candidate else 0)
        sheets = min(plain, flipped, key=score)
        sheets = _fill_voids(sheets, {entry[0]: entry for entry in entries},
                             board_w, board_l, gap)
    else:
        sheets = _pack_columns(entries, board_w, board_l, gap, usable_w, usable_l)
    result = [[(label, part) for _, label, part in sheet] for sheet in sheets]
    for sheet in result:
        _verify_sheet(sheet, board_w, board_l, gap)
    last_top = max((_bbox(part.outline)[3] for _, part in result[-1]),
                   default=gap)
    info = dict(sheets=len(result),
                parts=[label for label, _ in items],
                leftover_length_mm=round((board_l - last_top - gap) * 10, 3))
    return result, info
