"""Tk canvases that edit settings by dragging geometry.

DatPreviewCanvas shows the master generated from the current field
values (the bundled NACA 3418 preview) and turns drags on the spar
hole, the stringer guide and the trailing guide into field updates.
BalsaPreviewCanvas does the same for the secondary-structure tab,
drawing the reinforcement strip and the triangle part planned from
that master.  All position-to-value conversions live in
preview_geometry so they are testable without a display.
"""

import types
import tkinter as tk

from . import preview_geometry as pg
from . import sketch_store

_HIT_PX = 10


def _distance(a, b):
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** .5


def _direction(p1, p2):
    length = _distance(p1, p2)
    if length <= 0.:
        return (1., 0.)
    return ((p2[0] - p1[0]) / length, (p2[1] - p1[1]) / length)


def _same_ref(a, b):
    if a[0] != b[0] or a[2] != b[2]:
        return False
    if a[0] == 'entity':
        return a[1] is b[1]
    return a[1] == b[1]


def _snapshot_entity(entity):
    if entity['kind'] == 'circle':
        return (entity['center'], entity['radius'])
    return (entity['p1'], entity['p2'])


def _restore_entity(entity, snapshot):
    if entity['kind'] == 'circle':
        entity['center'], entity['radius'] = snapshot
    else:
        entity['p1'], entity['p2'] = snapshot


def _record_touches(record, entity):
    for key in ('a', 'b'):
        ref = record.get(key)
        if ref is not None and ref[0] == 'entity' and ref[1] is entity:
            return True
    return False


def _segment_distance(px, py, start, end):
    edge = (end[0] - start[0], end[1] - start[1])
    length_sq = edge[0] ** 2 + edge[1] ** 2
    if length_sq <= 0.:
        fraction = 0.
    else:
        fraction = min(1., max(0., ((px - start[0]) * edge[0]
                                    + (py - start[1]) * edge[1]) / length_sq))
    near = (start[0] + fraction * edge[0], start[1] + fraction * edge[1])
    return ((px - near[0]) ** 2 + (py - near[1]) ** 2) ** .5


class _PreviewCanvas(tk.Canvas):
    """Shared fit/transform and redraw scheduling for preview canvases."""

    _bottom_reserve = 0  # px kept free below the drawing (dimensions)

    def __init__(self, owner, get_settings, apply_change,
                 width=470, height=180):
        super().__init__(owner, width=width, height=height, background='white',
                         highlightthickness=1, highlightbackground='#999999')
        self._get_settings = get_settings
        self._apply_change = apply_change
        self._apply_change_raw = apply_change
        self._geometry = None
        self._scale = 1.
        self._origin = (0., 0.)
        self._fit_scale = 1.
        self._fit_origin = (0., 0.)
        self._zoom = 1.
        self._pan = (0., 0.)
        self._pan_start = None
        self._locked = set()
        self._mode = None  # None | ('create', kind) | ('constraint', name)
        self._sketch = []  # user-created entities, in data coordinates
        self._records = []  # constraint records over entities / built-ins
        self._fix_snapshots = {}
        self._mode_first = None
        self._pending = None  # creation in progress: (kind, start, current)
        self._selected = None
        self._drag_entity = None
        self._drag = None
        self._redraw_pending = False
        self._undo_stack = []
        self._redo_stack = []
        self._gesture_snapshot = None
        self._edit_window = None
        self._edit_commit = None
        self._edit_cancel = None
        self._edit_lock = None
        self.bind('<ButtonPress-1>', self._press)
        self.bind('<B1-Motion>', self._motion)
        self.bind('<ButtonRelease-1>', self._release)
        self.bind('<Escape>', self._on_escape_key)
        self.bind('<Delete>', self._on_delete_key)
        self.bind('<BackSpace>', self._on_delete_key)
        self.bind('<Double-Button-1>', self._double_click)
        self.bind('<MouseWheel>', self._wheel)
        self.bind('<Button-4>', self._wheel)
        self.bind('<Button-5>', self._wheel)
        self.bind('<<Pinch>>', self._pinch)
        try:
            touch_command = self.register(self._touchpad_scroll_d)
            self.tk.call('bind', self, '<TouchpadScroll>',
                         f'{touch_command} %D')
        except tk.TclError:
            pass  # Tk 8.6 has no TouchpadScroll event type
        self.bind('<Command-z>', self._undo_event)
        self.bind('<Command-Shift-z>', self._redo_event)
        self.bind('<Command-Shift-Z>', self._redo_event)
        self.bind('<Control-z>', self._undo_event)
        self.bind('<Control-Shift-z>', self._redo_event)
        self.bind('<Control-Shift-Z>', self._redo_event)
        self.bind('<Control-y>', self._redo_event)
        # The canvas has no real size until the window is mapped, and the
        # fit depends on it, so (re)draw whenever the size settles.
        self.bind('<Configure>', self._on_configure)
        self.redraw()

    # -- dimension labels and their inline editor -------------------------

    def _dim_line(self, start, end, color):
        self.create_line(start, end, fill=color, width=1)
        dx, dy = end[0] - start[0], end[1] - start[1]
        length = max(1., (dx * dx + dy * dy) ** .5)
        nx, ny = -dy / length * 3, dx / length * 3
        for px, py in (start, end):
            self.create_line(px - nx, py - ny, px + nx, py + ny,
                             fill=color, width=1)

    def _dim_suffix(self, name):
        return ' [固定]' if name in self._locked else ''

    def _dim_label(self, px_point, text, name, color):
        locked = name in self._locked
        text = f'{text}{self._dim_suffix(name)}'
        tags = ('dim', f'dim:{name}')
        item = self.create_text(px_point[0], px_point[1], text=text,
                                fill=color, tags=tags)
        bbox = self.bbox(item)
        if bbox:
            rect = self.create_rectangle(bbox[0] - 3, bbox[1] - 1,
                                         bbox[2] + 3, bbox[3] + 1,
                                         fill='white', outline=color, tags=tags,
                                         width=2 if locked else 1)
            self.tag_lower(rect, item)

    def _double_click(self, event):
        found = self.find_closest(event.x, event.y, halo=6)
        if not found:
            return
        tags = self.gettags(found[0])
        for tag in tags:
            if tag.startswith('edim:'):
                bbox = self.bbox(found[0])
                center = ((bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2)
                self._start_entity_edit(tag[5:], center)
                return
        for tag in tags:
            if tag.startswith('dim:'):
                bbox = self.bbox(found[0])
                center = ((bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2)
                self._start_edit(tag[4:], center)
                return

    def _start_edit(self, name, px_point):
        if self._edit_window is not None:
            return
        current = self._dimension_text(name)
        if current is None:
            return
        frame = tk.Frame(self, background='white', highlightthickness=1,
                         highlightbackground='#666666')
        entry = tk.Entry(frame, width=9, justify='center')
        entry.pack(side='left')
        lock_var = tk.BooleanVar(value=name in self._locked)

        def sync_entry():
            entry.config(state='disabled' if lock_var.get() else 'normal')

        check = tk.Checkbutton(frame, text='固定', variable=lock_var,
                               background='white', activebackground='white',
                               command=sync_entry)
        check.pack(side='left')
        window = self.create_window(px_point[0], px_point[1], window=frame)
        self._edit_window = window
        self._edit_lock = lock_var
        entry.insert(0, current)
        entry.select_range(0, 'end')
        sync_entry()
        if not lock_var.get():
            entry.focus_set()

        def close():
            self._edit_window = None
            self._edit_commit = None
            self._edit_cancel = None
            self._edit_lock = None
            try:
                frame.destroy()
            except tk.TclError:
                pass
            try:
                self.delete(window)
            except tk.TclError:
                pass

        def commit(event=None):
            locked = lock_var.get()
            text = entry.get()
            close()
            try:
                value = float(text)
            except ValueError:
                self.redraw()
                return
            self._push_history()
            if locked:
                self._locked.add(name)
            else:
                self._locked.discard(name)
            self._apply_dimension(name, value)
            self.redraw()

        def cancel(event=None):
            close()

        def maybe_cancel(event=None):
            def check_focus():
                if self._edit_window is None:
                    return
                focus = self.focus_get()
                if focus is not entry and focus is not check:
                    cancel()
            self.after(120, check_focus)

        def escape(event=None):
            # Escape cancels the edit in progress only. Returning 'break'
            # keeps the event from reaching the dialog's own Escape
            # binding, which would close the whole settings dialog.
            cancel()
            return 'break'

        self._edit_commit = commit
        self._edit_cancel = cancel
        entry.bind('<Return>', commit)
        entry.bind('<Escape>', escape)
        check.bind('<Escape>', escape)
        entry.bind('<FocusOut>', maybe_cancel)
        check.bind('<FocusOut>', maybe_cancel)

    def _dimension_text(self, name):
        return None

    def _apply_dimension(self, name, value):
        raise NotImplementedError

    # -- dimensions of created entities --

    def _entity_is_fixed(self, entity):
        return any(record['type'] == 'fix' and record['a'][0] == 'entity'
                   and record['a'][1] is entity for record in self._records)

    def _entity_measure(self, entity, measure):
        """A created entity's measure in millimetres (None if N/A)."""
        if entity['kind'] == 'line' and measure == 'length':
            return _distance(entity['p1'], entity['p2']) * 10.
        if entity['kind'] == 'circle' and measure == 'diameter':
            return entity['radius'] * 20.
        if entity['kind'] == 'rect' and measure == 'width':
            return abs(entity['p2'][0] - entity['p1'][0]) * 10.
        if entity['kind'] == 'rect' and measure == 'height':
            return abs(entity['p2'][1] - entity['p1'][1]) * 10.
        return None

    def _apply_entity_dimension(self, entity, measure, value_mm):
        value = value_mm / 10.
        if entity['kind'] == 'line' and measure == 'length':
            direction = _direction(entity['p1'], entity['p2'])
            if direction is None:
                return
            entity['p2'] = (entity['p1'][0] + direction[0] * value,
                            entity['p1'][1] + direction[1] * value)
        elif entity['kind'] == 'circle' and measure == 'diameter':
            entity['radius'] = value / 2.
        elif entity['kind'] == 'rect' and measure == 'width':
            sign = 1. if entity['p2'][0] >= entity['p1'][0] else -1.
            entity['p2'] = (entity['p1'][0] + sign * value, entity['p2'][1])
        elif entity['kind'] == 'rect' and measure == 'height':
            sign = 1. if entity['p2'][1] >= entity['p1'][1] else -1.
            entity['p2'] = (entity['p2'][0], entity['p1'][1] + sign * value)

    def _entity_dim_label(self, px_point, text, measure, enabled):
        tags = ('edim', f'edim:{measure}')
        color = '#7b2ff7' if enabled else '#999999'
        item = self.create_text(px_point[0], px_point[1], text=text,
                                fill=color, tags=tags)
        bbox = self.bbox(item)
        if bbox:
            rect = self.create_rectangle(bbox[0] - 3, bbox[1] - 1,
                                         bbox[2] + 3, bbox[3] + 1,
                                         fill='white', outline=color,
                                         tags=tags)
            self.tag_lower(rect, item)

    def _draw_entity_dimensions(self):
        entity = self._selected
        if entity is None or self._pending is not None:
            return
        enabled = not self._entity_is_fixed(entity)
        if entity['kind'] == 'line':
            a, b = self._to_px(entity['p1']), self._to_px(entity['p2'])
            mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            pixel_length = _distance(a, b)
            if pixel_length > 0:
                normal = (-(b[1] - a[1]) / pixel_length,
                          (b[0] - a[0]) / pixel_length)
                mid = (mid[0] + normal[0] * 16, mid[1] + normal[1] * 16)
            self._entity_dim_label(
                mid, f"{self._entity_measure(entity, 'length'):g} mm",
                'length', enabled)
        elif entity['kind'] == 'circle':
            cx, cy = self._to_px(entity['center'])
            point = (cx + entity['radius'] * self._scale + 30, cy)
            self._entity_dim_label(
                point, f"φ{self._entity_measure(entity, 'diameter'):g}",
                'diameter', enabled)
        else:  # rect: width below, height to the left
            x1, y1 = self._to_px(entity['p1'])
            x2, y2 = self._to_px(entity['p2'])
            self._entity_dim_label(
                ((x1 + x2) / 2, max(y1, y2) + 12),
                f"{self._entity_measure(entity, 'width'):g} mm",
                'width', enabled)
            self._entity_dim_label(
                (min(x1, x2) - 30, (y1 + y2) / 2),
                f"{self._entity_measure(entity, 'height'):g} mm",
                'height', enabled)

    def _start_entity_edit(self, measure, px_point):
        if self._edit_window is not None:
            return
        entity = self._selected
        if entity is None or self._entity_is_fixed(entity):
            return
        current = self._entity_measure(entity, measure)
        if current is None:
            return
        frame = tk.Frame(self, background='white', highlightthickness=1,
                         highlightbackground='#666666')
        entry = tk.Entry(frame, width=9, justify='center')
        entry.pack(side='left')
        window = self.create_window(px_point[0], px_point[1], window=frame)
        self._edit_window = window
        entry.insert(0, f'{current:g}')
        entry.select_range(0, 'end')
        entry.focus_set()

        def close():
            self._edit_window = None
            self._edit_commit = None
            self._edit_cancel = None
            try:
                frame.destroy()
            except tk.TclError:
                pass
            try:
                self.delete(window)
            except tk.TclError:
                pass

        def commit(event=None):
            text = entry.get()
            close()
            try:
                value = float(text)
            except ValueError:
                self.redraw()
                return
            if value <= 0.:
                self.redraw()
                return
            self._push_history()
            self._apply_entity_dimension(entity, measure, value)
            self._enforce_all(pin=entity)
            self.redraw()

        def cancel(event=None):
            close()

        def maybe_cancel(event=None):
            def check_focus():
                if self._edit_window is None:
                    return
                if self.focus_get() is not entry:
                    cancel()
            self.after(120, check_focus)

        def escape(event=None):
            cancel()
            return 'break'

        self._edit_commit = commit
        self._edit_cancel = cancel
        entry.bind('<Return>', commit)
        entry.bind('<Escape>', escape)
        entry.bind('<FocusOut>', maybe_cancel)

    def _on_configure(self, event):
        self._schedule_redraw()

    def _schedule_redraw(self):
        if self._redraw_pending:
            return
        self._redraw_pending = True
        self.after_idle(self._do_redraw)

    def _do_redraw(self):
        self._redraw_pending = False
        self.redraw()

    # -- zoom and pan ------------------------------------------------------

    def _zoom_at(self, x, y, factor):
        """Multiply the zoom by ``factor``, keeping the data point
        under (x, y) fixed on screen."""
        anchor = types.SimpleNamespace(x=x, y=y)
        before = self._to_data(anchor)
        self._zoom = min(12., max(0.2, self._zoom * factor))
        self._apply_view()
        after = self._to_px(before)
        self._pan = (self._pan[0] + x - after[0],
                     self._pan[1] + y - after[1])
        self._apply_view()
        self._schedule_redraw()

    def _wheel(self, event):
        if getattr(event, 'num', None) == 5 or getattr(event, 'delta', 0) < 0:
            factor = 1 / 1.12
        else:
            factor = 1.12
        self._zoom_at(event.x, event.y, factor)

    def _pinch(self, event):
        # Reserved for a future Tk with gesture events: Tk 9.0 does
        # not generate <<Pinch>> (TIP 570 is still a draft), so this
        # never fires there; the trackpad route is _touchpad_scroll.
        try:
            factor = 1. + float(getattr(event, 'delta', 0))
        except (TypeError, ValueError):
            return
        if factor <= 0.:
            return
        self._zoom_at(event.x, event.y, factor)

    def _touchpad_scroll_d(self, d_text):
        # Tk 9 delivers two-finger trackpad scrolls as TouchpadScroll
        # events (TIP 684) instead of MouseWheel; %D packs the signed
        # 16-bit x (high) and y (low) deltas, in the direction the
        # content moves (measured on the target Mac: a right-to-left
        # swipe gives negative dx).  The binding is made at the Tcl
        # level so the value consumed here is exactly %D; tkinter's
        # event.delta for this event type does not reliably carry it.
        # Scrolling pans the view, following the fingers.
        try:
            packed = int(d_text) & 0xFFFFFFFF
        except (TypeError, ValueError):
            return
        dx = packed >> 16
        if dx >= 0x8000:
            dx -= 0x10000
        dy = packed & 0xFFFF
        if dy >= 0x8000:
            dy -= 0x10000
        if not dx and not dy:
            return
        self._pan = (self._pan[0] + dx, self._pan[1] + dy)
        self._apply_view()
        self._schedule_redraw()

    def reset_view(self):
        self._zoom = 1.
        self._pan = (0., 0.)
        self.redraw()

    # -- tools and constraint modes (Fusion-style: arm, then click) --

    def set_mode(self, mode):
        """Arm a tool: None, ('create', kind) or ('constraint', name)."""
        self._mode = mode
        self._mode_first = None
        self._pending = None
        self.config(cursor='crosshair' if mode else '')

    def set_constraint_mode(self, mode):
        self.set_mode(('constraint', mode) if mode else None)

    def _press_head(self, event):
        """Mode/tool/sketch handling shared by both canvases.

        Returns True when the press was consumed."""
        try:
            self.focus_set()
        except tk.TclError:
            pass
        # The state before this press; _release turns it into an undo
        # entry when the gesture changed anything.
        self._gesture_snapshot = self._snapshot_state()
        if self._mode is not None and self._mode[0] == 'create':
            point = self._to_data(event)
            self._pending = (self._mode[1], point, point)
            return True
        if self._mode is not None and self._mode[0] == 'constraint':
            self._constraint_click(event)
            return True
        if self._on_dim_label(event):
            # A dimension label is a readout/editor, not geometry.
            # Consuming the press keeps the selection alive: the
            # second click of a double-click on an entity dimension
            # would otherwise clear the selection here, and the
            # editor in _double_click would never open.
            return True
        hit = self._entity_hit(event)
        if hit is not None:
            entity, part, _dist = hit
            self._selected = entity
            if not self._entity_fixed(entity):
                self._drag_entity = (entity, part, self._to_data(event),
                                     _snapshot_entity(entity))
            self.redraw()
            return True
        self._selected = None
        return False

    def _on_dim_label(self, event):
        found = self.find_closest(event.x, event.y, halo=6)
        if not found:
            return False
        return any(tag.startswith('dim:') or tag.startswith('edim:')
                   for tag in self.gettags(found[0]))

    def _motion_head(self, event):
        if self._pending is not None:
            kind, start, _current = self._pending
            self._pending = (kind, start, self._to_data(event))
            self.redraw()
            return True
        if self._drag_entity is not None:
            self._entity_drag_motion(event)
            return True
        return False

    def _constraint_click(self, event):
        name = self._mode[1]
        if name == 'fix':
            self._apply_constraint_click(event)
        elif name == 'equal' and self._equal_special(event):
            pass  # a canvas-specific equal target handled the click
        elif name in ('horizontal', 'vertical'):
            ref = self._line_ref_at(event)
            if ref is not None:
                self._toggle_unary(name, ref)
        elif name in ('parallel', 'perpendicular'):
            self._two_pick(self._line_ref_at(event),
                           lambda a, b: self._toggle_pair(name, a, b))
        elif name == 'equal':
            self._two_pick(self._line_or_circle_ref_at(event),
                           lambda a, b: self._toggle_pair(name, a, b))
        elif name == 'coincident':
            self._two_pick(self._point_ref_at(event),
                           lambda a, b: self._toggle_pair(name, a, b))
        elif name == 'concentric':
            self._two_pick(self._circle_ref_at(event),
                           lambda a, b: self._toggle_pair(name, a, b))

    def _apply_constraint_click(self, event):
        # Fix mode: dimension labels, then sketch entities, then the
        # built-in handles of the subclass.
        found = self.find_closest(event.x, event.y, halo=6)
        if found:
            for tag in self.gettags(found[0]):
                if tag.startswith('dim:'):
                    self._toggle_lock(tag[4:])
                    return
        hit = self._entity_hit(event)
        if hit is not None:
            self._toggle_unary('fix', ('entity', hit[0], None))
            return
        picked = self._pick(event)
        if picked is None:
            return
        kind, distance = picked
        if distance <= _HIT_PX:
            self._toggle_lock(self._DRAG_FIELDS[kind])

    def _equal_special(self, event):
        return False

    def _toggle_lock(self, name):
        if name in self._locked:
            self._locked.discard(name)
        else:
            self._locked.add(name)
        self.redraw()

    def _toggle_unary(self, kind, ref):
        for record in list(self._records):
            if record['type'] == kind and _same_ref(record['a'], ref):
                self._records.remove(record)
                if kind == 'fix':
                    self._fix_snapshots.pop(id(ref[1]), None)
                self.redraw()
                return
        if kind == 'fix' and ref[0] == 'entity':
            if not self._record_holds({'type': kind, 'a': ref}):
                return  # built-in geometry cannot be made to satisfy it
            self._fix_snapshots[id(ref[1])] = _snapshot_entity(ref[1])
        record = {'type': kind, 'a': ref}
        if not self._record_holds(record):
            return
        self._records.append(record)
        self._enforce_all()
        self.redraw()

    def _toggle_pair(self, kind, a, b):
        if _same_ref(a, b):
            return
        if a[0] == 'entity' and b[0] == 'builtin':
            # The engine moves the follower (b); a built-in cannot move,
            # so let the built-in drive and the entity follow.
            a, b = b, a
        for record in list(self._records):
            if record['type'] == kind and _same_ref(record['a'], a) \
                    and _same_ref(record['b'], b):
                self._records.remove(record)
                self.redraw()
                return
        if kind == 'equal':
            a_geo = self._ref_geometry(a)
            b_geo = self._ref_geometry(b)
            if a_geo is None or b_geo is None or a_geo[0] != b_geo[0] \
                    or a_geo[0] not in ('line', 'circle'):
                return  # Equal needs two lines or two circles
        record = {'type': kind, 'a': a, 'b': b}
        if not self._record_holds(record):
            return  # e.g. two built-ins that do not satisfy the relation
        self._records.append(record)
        self._enforce_all()
        self.redraw()

    def _two_pick(self, ref, make):
        if ref is None:
            self._mode_first = None
            return
        if self._mode_first is None:
            self._mode_first = ref
            return
        first = self._mode_first
        self._mode_first = None
        make(first, ref)

    def _record_holds(self, record):
        """True when the relation holds now or can be enforced.

        A relation between two built-ins (or on one built-in) can only
        be recorded when it already holds: built-in geometry is
        derived, so the environment verifies rather than moves it.
        Relations with a sketch entity on the follower side can always
        be enforced by moving that entity."""
        follower = record.get('b', record['a'])
        if follower[0] == 'entity':
            return True
        return self._check_record(record)

    # -- references and the constraint engine --

    def _builtin_geometry(self, key):
        return None  # subclasses expose their guides / holes here

    def _builtin_line_keys(self):
        return ()

    def _builtin_circle_keys(self):
        return ()

    def _ref_geometry(self, ref):
        kind, target, _key = ref
        if kind == 'entity':
            entity = target
            if entity['kind'] == 'line':
                return ('line', entity['p1'], entity['p2'])
            if entity['kind'] == 'circle':
                return ('circle', entity['center'], entity['radius'])
            return ('rect', entity['p1'], entity['p2'])
        return self._builtin_geometry(target)

    def _ref_point(self, ref):
        geometry = self._ref_geometry(ref)
        if geometry is None:
            return None
        key = ref[2]
        if geometry[0] == 'line':
            if key == 'p1':
                return geometry[1]
            if key == 'p2':
                return geometry[2]
            return ((geometry[1][0] + geometry[2][0]) / 2,
                    (geometry[1][1] + geometry[2][1]) / 2)
        if geometry[0] == 'circle':
            return geometry[1]
        if geometry[0] == 'rect':
            return geometry[1] if key == 'p1' else geometry[2]
        return None

    def _check_record(self, record):
        return self._apply_record(record, adjust=False)

    def _enforce_all(self, pin=None):
        for record in self._records:
            if (pin is not None and record.get('b') is not None
                    and record['b'][0] == 'entity'
                    and record['b'][1] is pin):
                # A dimension edit drives.  Against an entity driver,
                # enforce the record from the other side so the
                # edited entity keeps its new size and the
                # counterpart follows.  Against a built-in driver
                # (which cannot move), only check: the record shows
                # as violated rather than reverting the edit.
                if record['a'][0] == 'entity':
                    swapped = dict(record, a=record['b'], b=record['a'])
                    record['ok'] = self._apply_record(swapped,
                                                      adjust=True)
                else:
                    record['ok'] = self._apply_record(record,
                                                      adjust=False)
                continue
            record['ok'] = self._apply_record(record, adjust=True)

    def _apply_record(self, record, adjust):
        kind = record['type']
        tol = 1e-4
        if kind == 'fix':
            ref = record['a']
            if adjust and ref[0] == 'entity':
                snapshot = self._fix_snapshots.get(id(ref[1]))
                if snapshot is not None:
                    _restore_entity(ref[1], snapshot)
            return True
        if kind in ('horizontal', 'vertical'):
            geometry = self._ref_geometry(record['a'])
            if geometry is None or geometry[0] != 'line':
                return False
            if adjust and record['a'][0] == 'entity':
                entity = record['a'][1]
                if kind == 'horizontal':
                    entity['p2'] = (entity['p2'][0], entity['p1'][1])
                else:
                    entity['p2'] = (entity['p1'][0], entity['p2'][1])
                geometry = ('line', entity['p1'], entity['p2'])
            delta = (geometry[2][1] - geometry[1][1]) if kind == 'horizontal' \
                else (geometry[2][0] - geometry[1][0])
            return abs(delta) <= tol
        a_geo = self._ref_geometry(record['a'])
        b_geo = self._ref_geometry(record['b'])
        if a_geo is None or b_geo is None:
            return False
        follower = record['b'][1] if record['b'][0] == 'entity' else None
        if kind in ('parallel', 'perpendicular'):
            if a_geo[0] != 'line' or b_geo[0] != 'line':
                return False
            da = _direction(a_geo[1], a_geo[2])
            if adjust and follower is not None:
                length = _distance(follower['p1'], follower['p2'])
                target = da if kind == 'parallel' else (-da[1], da[0])
                follower['p2'] = (follower['p1'][0] + target[0] * length,
                                  follower['p1'][1] + target[1] * length)
                b_geo = ('line', follower['p1'], follower['p2'])
            db = _direction(b_geo[1], b_geo[2])
            cross = da[0] * db[1] - da[1] * db[0]
            dot = da[0] * db[0] + da[1] * db[1]
            return abs(cross) <= tol if kind == 'parallel' else abs(dot) <= tol
        if kind == 'equal':
            if a_geo[0] == 'line' and b_geo[0] == 'line':
                la = _distance(a_geo[1], a_geo[2])
                if adjust and follower is not None:
                    d = _direction(follower['p1'], follower['p2'])
                    follower['p2'] = (follower['p1'][0] + d[0] * la,
                                      follower['p1'][1] + d[1] * la)
                    b_geo = ('line', follower['p1'], follower['p2'])
                return abs(_distance(b_geo[1], b_geo[2]) - la) <= tol
            if a_geo[0] == 'circle' and b_geo[0] == 'circle':
                if adjust and follower is not None:
                    follower['radius'] = a_geo[2]
                    return True
                return abs(b_geo[2] - a_geo[2]) <= tol
            return False
        if kind == 'concentric':
            if a_geo[0] != 'circle' or b_geo[0] != 'circle':
                return False
            if adjust and follower is not None:
                follower['center'] = a_geo[1]
                return True
            return _distance(a_geo[1], b_geo[1]) <= tol
        if kind == 'coincident':
            pa = self._ref_point(record['a'])
            pb = self._ref_point(record['b'])
            if pa is None or pb is None:
                return False
            if adjust and record['b'][0] == 'entity':
                self._move_keypoint(record['b'], pa)
                return True
            return _distance(pa, pb) <= tol
        return False

    def _move_keypoint(self, ref, point):
        entity = ref[1]
        key = ref[2]
        if entity['kind'] == 'circle':
            entity['center'] = point
        elif key in ('p1', 'p2'):
            entity[key] = point

    # -- picking sketch entities and built-in references --

    def _entity_keypoints(self, entity):
        if entity['kind'] == 'circle':
            return [('center', entity['center'])]
        return [('p1', entity['p1']), ('p2', entity['p2'])]

    def _entity_hit(self, event):
        px = (event.x, event.y)
        best = None
        for entity in self._sketch:
            for key, point in self._entity_keypoints(entity):
                d = _distance(px, self._to_px(point))
                if d <= _HIT_PX and (best is None or d < best[2]):
                    best = (entity, key, d)
            body = self._entity_body_distance(entity, px)
            if body is not None and body <= _HIT_PX \
                    and (best is None or body < best[2]):
                part = 'rim' if entity['kind'] == 'circle' else 'body'
                best = (entity, part, body)
        return best

    def _entity_body_distance(self, entity, px):
        if entity['kind'] == 'line':
            return _segment_distance(px[0], px[1], self._to_px(entity['p1']),
                                     self._to_px(entity['p2']))
        if entity['kind'] == 'circle':
            center = self._to_px(entity['center'])
            return abs(_distance(px, center) - entity['radius'] * self._scale)
        if entity['kind'] == 'rect':
            x1, y1 = self._to_px(entity['p1'])
            x2, y2 = self._to_px(entity['p2'])
            corners = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
            return min(_segment_distance(px[0], px[1], corners[i],
                                         corners[(i + 1) % 4])
                       for i in range(4))
        return None

    def _line_ref_scored(self, event):
        hit = self._entity_hit(event)
        if hit is not None and hit[0]['kind'] == 'line':
            return (('entity', hit[0], None), hit[2])
        best = None
        for key in self._builtin_line_keys():
            geometry = self._builtin_geometry(key)
            if geometry is None or geometry[0] != 'line':
                continue
            d = _segment_distance(event.x, event.y, self._to_px(geometry[1]),
                                  self._to_px(geometry[2]))
            if d <= _HIT_PX and (best is None or d < best[1]):
                best = ((('builtin', key, None)), d)
        return best

    def _line_ref_at(self, event):
        scored = self._line_ref_scored(event)
        return scored[0] if scored is not None else None

    def _circle_ref_scored(self, event):
        hit = self._entity_hit(event)
        if hit is not None and hit[0]['kind'] == 'circle':
            return (('entity', hit[0], None), hit[2])
        for key in self._builtin_circle_keys():
            geometry = self._builtin_geometry(key)
            if geometry is None or geometry[0] != 'circle':
                continue
            center = self._to_px(geometry[1])
            d = min(abs(_distance((event.x, event.y), center)
                        - geometry[2] * self._scale),
                    _distance((event.x, event.y), center))
            if d <= _HIT_PX:
                return (('builtin', key, None), d)
        return None

    def _circle_ref_at(self, event):
        scored = self._circle_ref_scored(event)
        return scored[0] if scored is not None else None

    def _line_or_circle_ref_at(self, event):
        # The nearer target wins: a circle's centre point can sit almost
        # on a guide line, and the click means the point, not the line.
        line = self._line_ref_scored(event)
        circle = self._circle_ref_scored(event)
        if line is not None and circle is not None:
            return line[0] if line[1] <= circle[1] else circle[0]
        if line is not None:
            return line[0]
        if circle is not None:
            return circle[0]
        return None

    def _point_ref_at(self, event):
        px = (event.x, event.y)
        best = None
        for entity in self._sketch:
            for key, point in self._entity_keypoints(entity):
                d = _distance(px, self._to_px(point))
                if d <= _HIT_PX and (best is None or d < best[1]):
                    best = ((('entity', entity, key)), d)
        for key in self._builtin_line_keys():
            geometry = self._builtin_geometry(key)
            if geometry is None or geometry[0] != 'line':
                continue
            for end_key, point in (('p1', geometry[1]), ('p2', geometry[2])):
                d = _distance(px, self._to_px(point))
                if d <= _HIT_PX and (best is None or d < best[1]):
                    best = ((('builtin', key, end_key)), d)
        for key in self._builtin_circle_keys():
            geometry = self._builtin_geometry(key)
            if geometry is None or geometry[0] != 'circle':
                continue
            d = _distance(px, self._to_px(geometry[1]))
            if d <= _HIT_PX and (best is None or d < best[1]):
                best = ((('builtin', key, 'center')), d)
        return best[0] if best is not None else None

    def _entity_fixed(self, entity):
        return any(record['type'] == 'fix' and record['a'][0] == 'entity'
                   and record['a'][1] is entity for record in self._records)

    def _entity_drag_motion(self, event):
        entity, part, start_point, original = self._drag_entity
        point = self._to_data(event)
        _restore_entity(entity, original)
        if part == 'body':
            dx, dy = point[0] - start_point[0], point[1] - start_point[1]
            for key in ('p1', 'p2'):
                entity[key] = (entity[key][0] + dx, entity[key][1] + dy)
        elif part in ('p1', 'p2'):
            entity[part] = point
        elif part == 'center':
            entity['center'] = point
        elif part == 'rim':
            entity['radius'] = max(0.05, _distance(entity['center'], point))
        self._enforce_all()
        self.redraw()

    # -- drawing the sketch layer --

    _CONSTRAINT_LABELS = {'fix': '固定', 'horizontal': '水平',
                          'vertical': '垂直', 'parallel': '平行',
                          'perpendicular': '直交', 'equal': '等号',
                          'coincident': '一致', 'concentric': '同心'}

    def _draw_sketch(self):
        self._enforce_all()
        color = '#7b2ff7'
        for entity in self._sketch:
            selected = entity is self._selected
            width = 2 if selected else 1
            if entity['kind'] == 'line':
                start, end = self._to_px(entity['p1']), self._to_px(entity['p2'])
                self.create_line(start, end, fill=color, width=width)
                self._handle(start, color)
                self._handle(end, color)
            elif entity['kind'] == 'circle':
                cx, cy = self._to_px(entity['center'])
                r = entity['radius'] * self._scale
                self.create_oval(cx - r, cy - r, cx + r, cy + r,
                                 outline=color, width=width)
                self._handle((cx, cy), color)
            else:  # rect
                x1, y1 = self._to_px(entity['p1'])
                x2, y2 = self._to_px(entity['p2'])
                self.create_rectangle(x1, y1, x2, y2, outline=color,
                                      width=width)
                self._handle((x1, y1), color)
                self._handle((x2, y2), color)
        if self._pending is not None:
            kind, start, current = self._pending
            a, b = self._to_px(start), self._to_px(current)
            if kind == 'line':
                self.create_line(a, b, fill=color, dash=(4, 3))
            elif kind == 'circle':
                r = _distance(start, current) * self._scale
                self.create_oval(a[0] - r, a[1] - r, a[0] + r, a[1] + r,
                                 outline=color, dash=(4, 3))
            else:
                self.create_rectangle(a, b, outline=color, dash=(4, 3))
        self._draw_entity_dimensions()
        for record in self._records:
            point = self._ref_point(record.get('b', record['a']))
            if point is None:
                point = self._ref_point(record['a'])
            if point is None:
                continue
            x, y = self._to_px(point)
            ok = record.get('ok', True)
            self.create_text(x + 12, y - 12,
                             text=f"[{self._CONSTRAINT_LABELS[record['type']]}]",
                             fill='#2e8b57' if ok else '#c02020',
                             anchor='w')

    def _pick(self, event):
        return None

    # -- persistence (settings.json, via sketch_store) --

    def export_state(self):
        return sketch_store.serialize(self._sketch, self._records,
                                      self._locked, False)

    def import_state(self, data):
        if not data:
            return
        self._restore_state(data)
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._gesture_snapshot = None

    def _restore_state(self, data):
        entities, records, locked, _equal = sketch_store.deserialize(
            data, self._builtin_line_keys(), self._builtin_circle_keys())
        self._sketch = entities
        self._records = records
        self._locked = set(locked)
        self._fix_snapshots = {}
        for record in records:
            if record['type'] == 'fix' and record['a'][0] == 'entity':
                entity = record['a'][1]
                self._fix_snapshots[id(entity)] = _snapshot_entity(entity)
        self._selected = None
        self._mode_first = None
        self._pending = None
        self._drag = None
        self._drag_entity = None
        self._pan_start = None
        values = data.get('values') or {}
        if values:
            current = self._settings_values()
            for name, value in values.items():
                if current.get(name) != value:
                    self._apply_change_raw(name, value)
        self._enforce_all()
        self.redraw()

    # -- undo / redo (Command+Z / Command+Shift+Z) --

    def _settings_values(self):
        """The canvas-mediated setting values, for undo snapshots."""
        return {}

    def _snapshot_state(self):
        data = self.export_state()
        data['values'] = self._settings_values()
        return data

    def _push_history(self):
        self._undo_stack.append(self._snapshot_state())
        if len(self._undo_stack) > 100:
            del self._undo_stack[0]
        self._redo_stack.clear()

    def undo(self):
        if not self._undo_stack:
            return
        self._redo_stack.append(self._snapshot_state())
        self._restore_state(self._undo_stack.pop())

    def redo(self):
        if not self._redo_stack:
            return
        self._undo_stack.append(self._snapshot_state())
        self._restore_state(self._redo_stack.pop())

    def _undo_event(self, event=None):
        if self._edit_window is not None:
            return 'break'
        self.undo()
        return 'break'

    def _redo_event(self, event=None):
        if self._edit_window is not None:
            return 'break'
        self.redo()
        return 'break'

    def _start_pan(self, event):
        self._drag = 'pan'
        self._pan_start = (event.x, event.y, self._pan)

    def _pan_motion(self, event):
        start_x, start_y, pan = self._pan_start
        self._pan = (pan[0] + event.x - start_x, pan[1] + event.y - start_y)
        self.redraw()

    def _to_px(self, point):
        ox, oy = self._origin
        return (ox + point[0] * self._scale, oy - point[1] * self._scale)

    def _to_data(self, event):
        ox, oy = self._origin
        return ((event.x - ox) / self._scale, (oy - event.y) / self._scale)

    def _fit(self, points):
        xs = [point[0] for point in points]
        ys = [point[1] for point in points]
        width = max(xs) - min(xs)
        height = max(ys) - min(ys)
        reserve = self._bottom_reserve
        self._fit_scale = min((self.winfo_width() - 24) / width,
                              (self.winfo_height() - 24 - reserve) / height, 45.)
        self._fit_origin = (
            (self.winfo_width() - width * self._fit_scale) / 2
            - min(xs) * self._fit_scale,
            (self.winfo_height() - reserve + height * self._fit_scale) / 2
            + min(ys) * self._fit_scale)
        self._apply_view()

    def _apply_view(self):
        centre_x = self.winfo_width() / 2
        centre_y = self.winfo_height() / 2
        fit_x, fit_y = self._fit_origin
        self._scale = self._fit_scale * self._zoom
        self._origin = (centre_x + self._pan[0] + (fit_x - centre_x) * self._zoom,
                        centre_y + self._pan[1] + (fit_y - centre_y) * self._zoom)

    def _handle(self, px_point, color):
        x, y = px_point
        self.create_oval(x - 4, y - 4, x + 4, y + 4, fill=color, outline='white')

    def _release(self, event):
        if self._pending is not None:
            kind, start, current = self._pending
            self._pending = None
            entity = None
            if kind == 'line' and _distance(start, current) > 0.05:
                entity = {'kind': 'line', 'p1': start, 'p2': current}
            elif kind == 'circle' and _distance(start, current) > 0.05:
                entity = {'kind': 'circle', 'center': start,
                          'radius': _distance(start, current)}
            elif kind == 'rect' and abs(current[0] - start[0]) > 0.05 \
                    and abs(current[1] - start[1]) > 0.05:
                entity = {'kind': 'rect', 'p1': start, 'p2': current}
            if entity is not None:
                self._sketch.append(entity)
                self._selected = entity
            self.redraw()
        self._drag_entity = None
        self._drag = None
        self._pan_start = None
        snapshot = self._gesture_snapshot
        self._gesture_snapshot = None
        if snapshot is not None and snapshot != self._snapshot_state():
            self._undo_stack.append(snapshot)
            if len(self._undo_stack) > 100:
                del self._undo_stack[0]
            self._redo_stack.clear()

    def _on_escape_key(self, event=None):
        # Escape cancels only what is in progress: a creation drag or
        # the first pick of a two-pick constraint.
        if self._pending is not None:
            self._pending = None
            self.redraw()
            return 'break'
        if self._mode_first is not None:
            self._mode_first = None
            return 'break'

    def _on_delete_key(self, event=None):
        self.delete_selected()

    def delete_selected(self):
        entity = self._selected
        if entity is None:
            return
        self._push_history()
        self._sketch.remove(entity)
        self._records = [record for record in self._records
                         if not _record_touches(record, entity)]
        self._fix_snapshots.pop(id(entity), None)
        self._selected = None
        self.redraw()

    def _ready(self):
        return self.winfo_width() >= 50 and self.winfo_height() >= 50


class DatPreviewCanvas(_PreviewCanvas):
    """Drag editing for the dat-master (master generation) settings."""

    _bottom_reserve = 42
    _CLAMPS = {'spar_position_pct': pg.clamp_pct,
               'stringer3_position_pct': pg.clamp_pct,
               'spar_diameter_mm': pg.clamp_diameter_mm,
               'trailing_distance_mm': pg.clamp_trailing_mm}

    def redraw(self):
        if not self._ready():
            return  # not mapped yet; the Configure binding redraws later
        try:
            settings = self._get_settings()
            if settings is None:
                return
            geometry = pg.master_geometry(pg.preview_master(settings))
        except (OSError, ValueError):
            return  # keep the last good drawing while a field is invalid
        self._settings = settings
        self._geometry = geometry
        self._fit(geometry['outline'])
        self.delete('all')
        outline = [coord for point in geometry['outline']
                   for coord in self._to_px(point)]
        self.create_polygon(outline, outline='#444444', fill='#eef3f8', width=1)
        if geometry.get('outer_outline'):
            offset = [coord for point in geometry['outer_outline']
                      for coord in self._to_px(point)]
            self.create_line(offset, fill='#8a6d1f', width=1)
        for start, end in geometry.get('step_links', []):
            link = [coord for point in (start, end)
                    for coord in self._to_px(point)]
            self.create_line(link, fill='#8a6d1f', width=1)
        for start, end in geometry.get('leading_edge_links', []):
            link = [coord for point in (start, end)
                    for coord in self._to_px(point)]
            self.create_line(link, fill='#8a6d1f', width=1)
        if geometry.get('pipe_hole'):
            (px, py), pipe_radius = geometry['pipe_hole']
            cx, cy = self._to_px((px, py))
            r = pipe_radius * self._scale
            self.create_oval(cx - r, cy - r, cx + r, cy + r,
                             outline='#c02020', width=1)
        chord = [coord for point in geometry['chord']
                 for coord in self._to_px(point)]
        self.create_line(chord, fill='#bbbbbb', dash=(3, 3))
        self._draw_guide(geometry['trailing'], '#2e8b57')
        self._draw_guide(geometry['stringer'], '#2050c8')
        center = geometry['spar_center']
        if center is not None:
            radius = geometry['spar_radius_cm']
            cx, cy = self._to_px(center)
            r = radius * self._scale
            self.create_oval(cx - r, cy - r, cx + r, cy + r,
                             outline='#c02020', width=2)
            self._handle((cx, cy), '#c02020')
            self._handle((cx + r, cy), '#c02020')
        self._draw_dimensions(geometry, settings)
        self._draw_sketch()

    def _builtin_geometry(self, key):
        geometry = self._geometry
        if geometry is None:
            return None
        if key in ('chord', 'stringer', 'trailing'):
            start, end = geometry[key]
            return ('line', start, end)
        if key == 'spar':
            if geometry['spar_center'] is None:
                return None
            return ('circle', geometry['spar_center'],
                    geometry['spar_radius_cm'])
        return None

    def _builtin_line_keys(self):
        return ('chord', 'stringer', 'trailing')

    def _builtin_circle_keys(self):
        return ('spar',)

    def _draw_dimensions(self, geometry, settings):
        outline_px = [self._to_px(point) for point in geometry['outline']]
        bottom = max(y for _x, y in outline_px)
        leading, apex = geometry['chord_reference']
        leading_px = self._to_px(leading)
        apex_px = self._to_px(apex)

        def foot_px(data_point):
            fraction = pg.chord_fraction(data_point, leading, apex)
            foot = (leading[0] + fraction * (apex[0] - leading[0]),
                    leading[1] + fraction * (apex[1] - leading[1]))
            return self._to_px(foot)

        def position_row(foot, y, value, name, color):
            self.create_line(foot[0], foot[1], foot[0], y + 4, fill='#cccccc')
            self._dim_line((leading_px[0], y), (foot[0], y), color)
            self._dim_label(((leading_px[0] + foot[0]) / 2, y),
                            f'{value:g}%', name, color)

        self.create_line(leading_px[0], leading_px[1], leading_px[0],
                         bottom + 34, fill='#cccccc')
        if geometry['spar_center'] is not None:
            spar_foot = foot_px(geometry['spar_center'])
            position_row(spar_foot, bottom + 14, settings.spar_position_pct,
                         'spar_position_pct', '#c02020')
        stringer_mid = ((geometry['stringer'][0][0]
                         + geometry['stringer'][1][0]) / 2,
                        (geometry['stringer'][0][1]
                         + geometry['stringer'][1][1]) / 2)
        position_row(foot_px(stringer_mid), bottom + 32,
                     settings.stringer3_position_pct, 'stringer3_position_pct',
                     '#2050c8')
        if geometry['spar_center'] is not None:
            cx, cy = self._to_px(geometry['spar_center'])
            r = geometry['spar_radius_cm'] * self._scale
            self._dim_label((cx + r + 18, cy - r - 4),
                            f'φ{settings.spar_diameter_mm:g}',
                            'spar_diameter_mm', '#c02020')
        ends = [self._to_px(point) for point in geometry['trailing']]
        upper_end = min(ends, key=lambda point: point[1])
        self.create_line(apex_px, upper_end, fill='#2e8b57', dash=(2, 2))
        middle = ((apex_px[0] + upper_end[0]) / 2 + 14,
                  (apex_px[1] + upper_end[1]) / 2)
        self._dim_label(middle, f'{settings.trailing_distance_mm:g} mm',
                        'trailing_distance_mm', '#2e8b57')

    def _dimension_text(self, name):
        settings = getattr(self, '_settings', None)
        if settings is None:
            return None
        return f'{getattr(settings, name):g}'

    def _apply_dimension(self, name, value):
        self._apply_change(name, self._CLAMPS[name](value))

    _VALUE_FIELDS = ('spar_position_pct', 'spar_diameter_mm',
                     'stringer3_position_pct', 'trailing_distance_mm')

    def _settings_values(self):
        settings = self._get_settings()
        if settings is None:
            return {}
        return {name: getattr(settings, name) for name in self._VALUE_FIELDS}

    def _draw_guide(self, segment, color):
        start = self._to_px(segment[0])
        end = self._to_px(segment[1])
        self.create_line(start, end, fill=color, width=3)
        middle = ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
        self._handle(middle, color)

    _DRAG_FIELDS = {'spar_rim': 'spar_diameter_mm', 'spar': 'spar_position_pct',
                    'stringer': 'stringer3_position_pct',
                    'trailing': 'trailing_distance_mm'}

    def _pick(self, event):
        if self._geometry is None:
            return None
        geometry = self._geometry
        candidates = []
        if geometry['spar_center'] is not None:
            center = self._to_px(geometry['spar_center'])
            rim = (center[0] + geometry['spar_radius_cm'] * self._scale,
                   center[1])
            candidates += [
                ('spar_rim', ((event.x - rim[0]) ** 2
                              + (event.y - rim[1]) ** 2) ** .5),
                ('spar', ((event.x - center[0]) ** 2
                          + (event.y - center[1]) ** 2) ** .5),
            ]
        candidates += [
            ('stringer', _segment_distance(
                event.x, event.y, self._to_px(geometry['stringer'][0]),
                self._to_px(geometry['stringer'][1]))),
            ('trailing', _segment_distance(
                event.x, event.y, self._to_px(geometry['trailing'][0]),
                self._to_px(geometry['trailing'][1]))),
        ]
        return min(candidates, key=lambda item: item[1])

    def _press(self, event):
        if self._press_head(event):
            return
        picked = self._pick(event)
        if picked is None:
            return
        kind, distance = picked
        if distance <= _HIT_PX and self._DRAG_FIELDS[kind] not in self._locked:
            self._drag = kind
            self._motion(event)
        else:
            self._start_pan(event)

    def _motion(self, event):
        if self._motion_head(event):
            return
        if self._drag == 'pan':
            self._pan_motion(event)
            return
        if not self._drag or self._geometry is None:
            return
        geometry = self._geometry
        leading, apex = geometry['chord']
        ref_leading, ref_apex = geometry['chord_reference']
        point = self._to_data(event)
        if self._drag == 'spar':
            self._apply_change('spar_position_pct',
                               pg.clamp_pct(pg.position_pct(
                                   point, ref_leading, ref_apex)))
        elif self._drag == 'spar_rim':
            self._apply_change('spar_diameter_mm', pg.clamp_diameter_mm(
                pg.spar_diameter_mm(geometry['spar_center'], point)))
        elif self._drag == 'stringer':
            self._apply_change('stringer3_position_pct',
                               pg.clamp_pct(pg.position_pct(
                                   point, ref_leading, ref_apex)))
        elif self._drag == 'trailing':
            self._apply_change('trailing_distance_mm', pg.clamp_trailing_mm(
                pg.trailing_distance_mm(point, geometry['apex'])))


class BalsaPreviewCanvas(_PreviewCanvas):
    """Drag editing for the secondary-structure (balsa) settings.

    The reinforcement strip and the triangle part are planned
    independently: each keeps its last successfully planned geometry,
    so a value that makes one part unplannable does not freeze the
    other's drawing or handles.
    """

    # The one pair of values an Equal constraint can bind in this view:
    # the triangle part's upper and lower cutting distances.
    _EQUAL_PAIR = frozenset({'triangle_upper_distance_mm',
                             'triangle_lower_distance_mm'})

    def __init__(self, *args, **kwargs):
        self._drag_start = None
        self._drag_value = 0.
        self._view = 'balsa'
        self._strip = None
        self._triangle = None
        self._equal_fields = None
        self._equal_first = None
        super().__init__(*args, **kwargs)
        raw_apply = self._apply_change

        def apply_change(name, value):
            raw_apply(name, value)
            if self._equal_fields and name in self._equal_fields:
                for other in self._equal_fields:
                    if other != name:
                        raw_apply(other, value)

        self._apply_change = apply_change

    def equal_active(self):
        return self._equal_fields is not None

    def export_state(self):
        data = super().export_state()
        data['equal'] = self._equal_fields is not None
        return data

    def _restore_state(self, data):
        super()._restore_state(data)
        self._equal_fields = self._EQUAL_PAIR if data.get('equal') else None
        self.redraw()

    _VALUE_FIELDS = ('stringer_offset_mm', 'hole_diameter_mm',
                     'plate_thickness_mm', 'triangle_offset_mm',
                     'triangle_rectangle_width_mm',
                     'triangle_rectangle_depth_mm',
                     'triangle_upper_distance_mm',
                     'triangle_lower_distance_mm',
                     'triangle_upper_hole_shift_mm')

    def _settings_values(self):
        settings = self._get_settings()
        if not settings:
            return {}
        balsa = settings[1]
        return {name: getattr(balsa, name) for name in self._VALUE_FIELDS}

    def _dim_suffix(self, name):
        suffix = super()._dim_suffix(name)
        if self._equal_fields and name in self._equal_fields:
            suffix += ' [等号]'
        return suffix

    def _equal_special(self, event):
        """The triangle distances are this canvas's built-in Equal pair;
        returns True when the click belonged to them."""
        field = self._equal_target(event)
        if field is None:
            self._equal_first = None
            return False
        if self._equal_fields and field in self._equal_fields:
            # Clicking a bound member in Equal mode releases the pair.
            self._equal_fields = None
            self._equal_first = None
            self.redraw()
            return True
        if self._equal_first is None:
            self._equal_first = field
            return True
        if field != self._equal_first:
            first = self._equal_first
            self._equal_first = None
            self._equal_fields = self._EQUAL_PAIR
            settings = self._get_settings()
            if settings is not None:
                # As in Fusion, the second-picked value follows the first.
                self._apply_change(field, getattr(settings[1], first))
            self.redraw()
        return True

    def _equal_target(self, event):
        found = self.find_closest(event.x, event.y, halo=6)
        if found:
            for tag in self.gettags(found[0]):
                if tag.startswith('dim:') and tag[4:] in self._EQUAL_PAIR:
                    return tag[4:]
        picked = self._pick(event)
        if picked is not None:
            kind, distance = picked
            if distance <= _HIT_PX and kind in ('upper', 'lower'):
                return self._DRAG_FIELDS[kind]
        return None

    def set_view(self, mode):
        """Switch the fitted part: 'balsa' (the strip) or 'triangle'.

        Each view fits the canvas to its own part, so both parts are
        shown large enough for their handles and dimensions.
        """
        if mode in ('balsa', 'triangle') and mode != self._view:
            self._view = mode
            self._zoom = 1.
            self._pan = (0., 0.)
            self.redraw()

    def redraw(self):
        if not self._ready():
            return
        settings = self._get_settings()
        if settings is None:
            return
        self._balsa_settings = settings[1]
        try:
            self._strip = pg.strip_preview(*settings)
        except (OSError, ValueError):
            pass  # keep the last good strip while its planning fails
        try:
            self._triangle = pg.triangle_preview(*settings)
        except (OSError, ValueError):
            pass  # keep the last good triangle while its planning fails
        if self._strip is None and self._triangle is None:
            return
        outline_source = self._strip if self._strip is not None else self._triangle
        if self._view == 'triangle' and self._triangle is not None:
            points = (self._triangle['triangle'] + self._triangle['rectangle']
                      + [center for center, _radius
                         in self._triangle['triangle_holes']])
        elif self._view == 'balsa' and self._strip is not None:
            strip = self._strip
            points = (strip['strip'] + list(strip['stringer'])
                      + [point for segment in strip['offsets']
                         for point in segment]
                      + [center for center, _radius
                         in strip['support_holes']])
        else:
            points = outline_source['outline']
        self._fit(points)
        self.delete('all')
        outline = [coord for point in outline_source['outline']
                   for coord in self._to_px(point)]
        self.create_polygon(outline, outline='#bbbbbb', fill='#f7f7f7', width=1)
        if self._strip is not None:
            self._draw_strip(self._strip)
        if self._triangle is not None:
            self._draw_triangle(self._triangle)
        self._draw_sketch()

    def _builtin_geometry(self, key):
        strip = self._strip
        if strip is None:
            return None
        if key == 'stringer':
            start, end = strip['stringer']
            return ('line', start, end)
        if key == 'offset' and strip['offsets']:
            start, end = strip['offsets'][0]
            return ('line', start, end)
        if key == 'hole' and strip['support_holes']:
            center, radius = strip['support_holes'][0]
            return ('circle', center, radius)
        return None

    def _builtin_line_keys(self):
        return ('stringer', 'offset')

    def _builtin_circle_keys(self):
        return ('hole',)

    def _draw_strip(self, geometry):
        guide = [coord for point in geometry['stringer']
                 for coord in self._to_px(point)]
        self.create_line(guide, fill='#9db8e8', dash=(2, 3))
        strip = [coord for point in geometry['strip']
                 for coord in self._to_px(point)]
        self.create_polygon(strip, outline='#2050c8', fill='#dbe7ff', width=1)
        for segment in geometry['offsets']:
            start = self._to_px(segment[0])
            end = self._to_px(segment[1])
            self.create_line(start, end, fill='#2050c8', dash=(4, 3))
        for center, radius in geometry['support_holes']:
            self._circle(center, radius, '#c02020')
        if self._view == 'balsa':
            self._strip_dimensions(geometry)

    def _strip_dimensions(self, geometry):
        settings = self._balsa_settings
        start, end = geometry['stringer']
        mid = ((geometry['offsets'][0][0][0] + geometry['offsets'][0][1][0]) / 2,
               (geometry['offsets'][0][0][1] + geometry['offsets'][0][1][1]) / 2)
        edge = (end[0] - start[0], end[1] - start[1])
        length = (edge[0] ** 2 + edge[1] ** 2) ** .5
        unit = (edge[0] / length, edge[1] / length)
        along = (mid[0] - start[0]) * unit[0] + (mid[1] - start[1]) * unit[1]
        foot = (start[0] + along * unit[0], start[1] + along * unit[1])
        foot_px, mid_px = self._to_px(foot), self._to_px(mid)
        self._dim_line(foot_px, mid_px, '#2050c8')
        label = ((foot_px[0] + mid_px[0]) / 2, (foot_px[1] + mid_px[1]) / 2 - 10)
        self._dim_label(label, f'{settings.stringer_offset_mm:g} mm',
                        'stringer_offset_mm', '#2050c8')
        if geometry['support_holes']:
            center, radius = geometry['support_holes'][0]
            cx, cy = self._to_px(center)
            self._dim_label((cx + radius * self._scale + 16, cy - 8),
                            f'φ{settings.hole_diameter_mm:g}',
                            'hole_diameter_mm', '#c02020')

    def _draw_triangle(self, geometry):
        triangle = [coord for point in geometry['triangle']
                    for coord in self._to_px(point)]
        self.create_polygon(triangle, outline='#2e8b57', fill='#e2f2e6', width=1)
        rectangle = [coord for point in geometry['rectangle']
                     for coord in self._to_px(point)]
        self.create_polygon(rectangle, outline='#e07b00', fill='', width=2)
        for index, (center, radius) in enumerate(geometry['triangle_holes']):
            self._circle(center, radius, '#c02020')
            if index == geometry['upper_hole_index']:
                self._handle(self._to_px(center), '#c02020')
        self._handle(self._to_px(geometry['upper_point']), '#2e8b57')
        self._handle(self._to_px(geometry['lower_point']), '#2e8b57')
        if self._view == 'triangle':
            self._triangle_dimensions(geometry)

    def _triangle_dimensions(self, geometry):
        settings = self._balsa_settings
        foot_px = self._to_px(geometry['rect_foot'])
        end_px = self._to_px(geometry['rect_end'])
        self._dim_line(foot_px, end_px, '#e07b00')
        nx, ny = geometry['rect_normal']
        normal_px = (nx, -ny)
        ax, ay = geometry['rect_across']
        across_px = (ax, -ay)
        corners = [self._to_px(point) for point in geometry['rectangle']]
        # The rectangle is small even in this view, so its three labels
        # are pushed out in different directions with leader lines;
        # side by side they would overlap and clicks would land on the
        # wrong dimension.
        back = (end_px[0] - foot_px[0], end_px[1] - foot_px[1])
        back_len = max(1., (back[0] ** 2 + back[1] ** 2) ** .5)
        back = (back[0] / back_len, back[1] / back_len)
        offset_mid = ((foot_px[0] + end_px[0]) / 2, (foot_px[1] + end_px[1]) / 2)
        offset_label = (offset_mid[0] - back[0] * 48, offset_mid[1] - back[1] * 48)
        self.create_line(offset_mid, offset_label, fill='#bbbbbb')
        self._dim_label(offset_label, f'{settings.triangle_offset_mm:g} mm',
                        'triangle_offset_mm', '#e07b00')
        width_line = [(corners[0][0] - normal_px[0] * 10,
                       corners[0][1] - normal_px[1] * 10),
                      (corners[1][0] - normal_px[0] * 10,
                       corners[1][1] - normal_px[1] * 10)]
        self._dim_line(*width_line, '#e07b00')
        width_mid = ((width_line[0][0] + width_line[1][0]) / 2,
                     (width_line[0][1] + width_line[1][1]) / 2)
        width_label = (width_mid[0] - normal_px[0] * 36,
                       width_mid[1] - normal_px[1] * 36)
        self.create_line(width_mid, width_label, fill='#bbbbbb')
        self._dim_label(width_label,
                        f'{settings.triangle_rectangle_width_mm:g} mm',
                        'triangle_rectangle_width_mm', '#e07b00')
        depth_line = [(corners[1][0] + across_px[0] * 10,
                       corners[1][1] + across_px[1] * 10),
                      (corners[2][0] + across_px[0] * 10,
                       corners[2][1] + across_px[1] * 10)]
        self._dim_line(*depth_line, '#e07b00')
        depth_mid = ((depth_line[0][0] + depth_line[1][0]) / 2,
                     (depth_line[0][1] + depth_line[1][1]) / 2)
        depth_label = (depth_mid[0] + across_px[0] * 44,
                       depth_mid[1] + across_px[1] * 44)
        self.create_line(depth_mid, depth_label, fill='#bbbbbb')
        self._dim_label(depth_label,
                        f'{settings.triangle_rectangle_depth_mm:g} mm',
                        'triangle_rectangle_depth_mm', '#e07b00')
        apex_px = self._to_px(geometry['apex'])
        upper_px = self._to_px(geometry['upper_point'])
        lower_px = self._to_px(geometry['lower_point'])
        self.create_line(apex_px, upper_px, fill='#2e8b57', dash=(2, 2))
        self._dim_label(((apex_px[0] + upper_px[0]) / 2,
                         (apex_px[1] + upper_px[1]) / 2 - 10),
                        f'{settings.triangle_upper_distance_mm:g} mm',
                        'triangle_upper_distance_mm', '#2e8b57')
        self.create_line(upper_px, lower_px, fill='#2e8b57', dash=(2, 2))
        self._dim_label(((upper_px[0] + lower_px[0]) / 2,
                         (upper_px[1] + lower_px[1]) / 2 + 12),
                        f'{settings.triangle_lower_distance_mm:g} mm',
                        'triangle_lower_distance_mm', '#2e8b57')
        if geometry['upper_hole_index'] is not None:
            center = geometry['triangle_holes'][geometry['upper_hole_index']][0]
            cx, cy = self._to_px(center)
            self._dim_label((cx, cy - 34),
                            f'前縁へ {settings.triangle_upper_hole_shift_mm:g} mm',
                            'triangle_upper_hole_shift_mm', '#c02020')

    _BALSA_MAXIMA = {'stringer_offset_mm': 200., 'hole_diameter_mm': 50.,
                     'triangle_offset_mm': 400.,
                     'triangle_rectangle_width_mm': 100.,
                     'triangle_rectangle_depth_mm': 100.,
                     'triangle_upper_distance_mm': 600.,
                     'triangle_lower_distance_mm': 600.}

    def _dimension_text(self, name):
        settings = getattr(self, '_balsa_settings', None)
        if settings is None:
            return None
        return f'{getattr(settings, name):g}'

    def _apply_dimension(self, name, value):
        if name == 'triangle_upper_hole_shift_mm':
            value = pg.clamp_shift_mm(value)
        else:
            value = pg.clamp_positive_mm(value, self._BALSA_MAXIMA[name])
        self._apply_change(name, value)

    def _circle(self, center, radius_cm, color):
        cx, cy = self._to_px(center)
        r = radius_cm * self._scale
        self.create_oval(cx - r, cy - r, cx + r, cy + r, outline=color, width=1)

    def _pick(self, event):
        px = (event.x, event.y)
        candidates = []
        strip, triangle = self._strip, self._triangle
        if triangle is not None:
            if triangle['upper_hole_index'] is not None:
                center = self._to_px(
                    triangle['triangle_holes'][triangle['upper_hole_index']][0])
                candidates.append(('shift', ((px[0] - center[0]) ** 2
                                              + (px[1] - center[1]) ** 2) ** .5))
            for name, point in (('upper', triangle['upper_point']),
                                ('lower', triangle['lower_point'])):
                hx, hy = self._to_px(point)
                candidates.append((name, ((px[0] - hx) ** 2
                                           + (px[1] - hy) ** 2) ** .5))
            corners = [self._to_px(point) for point in triangle['rectangle']]
            candidates.append(('rect_depth', _segment_distance(
                px[0], px[1], corners[2], corners[3])))
            candidates.append(('rect_width', min(
                _segment_distance(px[0], px[1], corners[1], corners[2]),
                _segment_distance(px[0], px[1], corners[3], corners[0]))))
            candidates.append(('rect_offset', _segment_distance(
                px[0], px[1], corners[0], corners[1])))
        if strip is not None:
            for center, radius in strip['support_holes']:
                cx, cy = self._to_px(center)
                from_center = ((px[0] - cx) ** 2 + (px[1] - cy) ** 2) ** .5
                # Grabbing the rim or the centre both start a diameter drag.
                candidates.append(('hole', min(from_center,
                                               abs(from_center
                                                   - radius * self._scale))))
            for segment in strip['offsets']:
                candidates.append(('offset', _segment_distance(
                    px[0], px[1], self._to_px(segment[0]),
                    self._to_px(segment[1]))))
        if not candidates:
            return None
        return min(candidates, key=lambda item: item[1])

    def _press(self, event):
        if self._press_head(event):
            return
        picked = self._pick(event)
        if picked is None:
            self._start_pan(event)
            return
        kind, distance = picked
        if distance > _HIT_PX or self._DRAG_FIELDS[kind] in self._locked:
            self._start_pan(event)
            return
        self._drag = kind
        if self._drag == 'shift':
            settings = self._get_settings()
            self._drag_start = self._to_data(event)
            self._drag_value = settings[1].triangle_upper_hole_shift_mm \
                if settings is not None else 0.
        elif self._drag != 'hole':
            # A hole grabbed by its centre must not fire on press: the
            # centre converts to a zero diameter.  Real drags always
            # deliver motion events.
            self._motion(event)

    _DRAG_FIELDS = {'offset': 'stringer_offset_mm', 'hole': 'hole_diameter_mm',
                    'rect_offset': 'triangle_offset_mm',
                    'rect_width': 'triangle_rectangle_width_mm',
                    'rect_depth': 'triangle_rectangle_depth_mm',
                    'upper': 'triangle_upper_distance_mm',
                    'lower': 'triangle_lower_distance_mm',
                    'shift': 'triangle_upper_hole_shift_mm'}

    def _motion(self, event):
        if self._motion_head(event):
            return
        if self._drag == 'pan':
            self._pan_motion(event)
            return
        if not self._drag:
            return
        point = self._to_data(event)
        strip, triangle = self._strip, self._triangle
        if self._drag == 'offset' and strip is not None:
            self._apply_change('stringer_offset_mm', pg.clamp_positive_mm(
                pg.line_distance_mm(point, *strip['stringer']), 200.))
        elif self._drag == 'hole' and strip is not None:
            center = min((c for c, _r in strip['support_holes']),
                         key=lambda c: abs(self._to_px(c)[0] - event.x)
                         + abs(self._to_px(c)[1] - event.y))
            self._apply_change('hole_diameter_mm', pg.clamp_positive_mm(
                pg.diameter_mm(center, point), 50.))
        elif self._drag == 'rect_offset' and triangle is not None:
            self._apply_change('triangle_offset_mm', pg.clamp_positive_mm(
                pg.triangle_offset_mm(point, triangle['rect_foot'],
                                      triangle['rect_normal']), 400.))
        elif self._drag == 'rect_width' and triangle is not None:
            self._apply_change('triangle_rectangle_width_mm',
                               pg.clamp_positive_mm(
                                   pg.rectangle_width_mm(
                                       point, triangle['rect_end'],
                                       triangle['rect_across']), 100.))
        elif self._drag == 'rect_depth' and triangle is not None:
            self._apply_change('triangle_rectangle_depth_mm',
                               pg.clamp_positive_mm(
                                   pg.rectangle_depth_mm(
                                       point, triangle['rect_end'],
                                       triangle['rect_normal']), 100.))
        elif self._drag == 'upper' and triangle is not None:
            self._apply_change('triangle_upper_distance_mm',
                               pg.clamp_positive_mm(
                                   pg.point_distance_mm(point, triangle['apex']),
                                   600.))
        elif self._drag == 'lower' and triangle is not None:
            self._apply_change('triangle_lower_distance_mm',
                               pg.clamp_positive_mm(
                                   pg.point_distance_mm(
                                       point, triangle['upper_point']), 600.))
        elif self._drag == 'shift' and triangle is not None \
                and self._drag_start is not None:
            delta = pg.shift_delta_mm(self._drag_start, point,
                                      triangle['leading'], triangle['apex'])
            self._apply_change('triangle_upper_hole_shift_mm',
                               pg.clamp_shift_mm(self._drag_value + delta))
