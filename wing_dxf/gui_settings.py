"""Desktop editor for the secondary structure and G-code preparation settings."""

from dataclasses import fields
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk

from .balsa_settings import BalsaSettings
from .dat_master import DatMasterSettings
from .gcode_settings import GCodeSettings
from .gui_preview import BalsaPreviewCanvas, DatPreviewCanvas
from .nesting import NestingSettings
from .settings import Settings, save_team_rules


BALSA_FIELDS = (
    ('support_hole_margin_mm', '補強用バルサの穴の余白'),
    ('triangle_shift_reference_mm', '三角の上側穴の基準移動量（文字線配置時）'),
    ('triangle_hole_margin_mm', '三角の穴の通常余白'),
    ('triangle_min_hole_margin_mm', '三角の穴の最小余白（再配置時）'),
    ('label_margin_mm', '文字の余白（共通）'),
    ('stringer_offset_mm', '補強用バルサのストリンガー線からの両側距離'),
    ('hole_diameter_mm', '位置合わせ穴の直径'),
    ('cnc_thickness_mm', 'CNCリブの板厚'),
    ('plate_thickness_mm', 'バルサの板厚'),
    ('triangle_offset_mm', '三角の長方形穴までの距離'),
    ('triangle_rectangle_width_mm', '三角の長方形穴の幅'),
    ('triangle_rectangle_depth_mm', '三角の長方形穴の奥行き'),
    ('triangle_upper_distance_mm', '三角の後縁から上側交点までの距離'),
    ('triangle_lower_distance_mm', '三角の上側から下側交点までの距離'),
    ('triangle_upper_hole_shift_mm', '三角の上側穴を前縁へ移す距離'),
    ('hole_color_aci', 'バルサの穴の色（ACI）'),
    ('label_color_aci', 'バルサの文字の色（ACI）'),
)
ORIGIN_DIRECTIONS = ('Y−', 'Y＋')


def _icon_distance(x, y, cx=9.5, cy=9.5):
    return ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5


# Pixel predicates for the 20x20 Fusion-style tool icons, drawn in a
# neutral dark grey on transparency.
_ICON_DRAWS = {
    'line': lambda x, y: 3 <= x <= 16 and abs(x + y - 19) <= 1,
    'circle': lambda x, y: abs(_icon_distance(x, y) - 6.5) <= 1.,
    'rect': lambda x, y: (x in (4, 15) and 5 <= y <= 14)
    or (y in (5, 14) and 4 <= x <= 15),
    'fix': lambda x, y: _icon_distance(x, y, 10, 5) <= 2.2
    or (x == 10 and 5 <= y <= 13) or (y == 16 and 5 <= x <= 15),
    'horizontal': lambda x, y: (y == 10 and 3 <= x <= 16)
    or (x in (3, 16) and 7 <= y <= 13),
    'vertical': lambda x, y: (x == 10 and 3 <= y <= 16)
    or (y in (3, 16) and 7 <= x <= 13),
    'parallel': lambda x, y: 4 <= x <= 15 and 4 <= y <= 15
    and (abs(x + y - 15) <= 1 or abs(x + y - 23) <= 1),
    'perpendicular': lambda x, y: (y == 15 and 4 <= x <= 15)
    or (x == 4 and 4 <= y <= 15),
    'coincident': lambda x, y: 5 <= x <= 14 and 5 <= y <= 14
    and (abs(x - y) <= 1 or abs(x + y - 19) <= 1),
    'concentric': lambda x, y: abs(_icon_distance(x, y) - 6.5) <= 1.
    or abs(_icon_distance(x, y) - 2.8) <= 1.,
    'equal': lambda x, y: (6 <= y <= 8 or 12 <= y <= 14) and 4 <= x <= 15,
}


def _tool_icon(draw):
    """A 20x20 PhotoImage whose dark pixels follow ``draw(x, y)``;
    every other pixel is transparent."""
    image = tk.PhotoImage(width=20, height=20)
    image.put('#444444', to=(0, 0, 20, 20))
    for y in range(20):
        for x in range(20):
            if not draw(x, y):
                image.transparency_set(x, y, True)
    return image
DAT_FIELDS = (
    ('spar_position_pct', '桁穴の位置（翼弦に対する割合）', '%'),
    ('spar_diameter_mm', '桁穴の直径', 'mm'),
    ('spar_hole_offset_mm', '桁穴オフセット（垂線方向）', 'mm'),
    ('spar_chord_offset_mm', '桁穴オフセット（翼弦方向）', 'mm'),
    ('pipe_offset_x_mm', 'アルミパイプ穴位置X（前縁点から）', 'mm'),
    ('pipe_offset_y_mm', 'アルミパイプ穴位置Y（前縁点から）', 'mm'),
    ('pipe_diameter_mm', 'アルミパイプ穴の直径', 'mm'),
    ('angle_of_attack_deg', '迎角', '°'),
    ('stringer1_position_pct', 'ストリンガー窪み位置1（前縁からの割合）', '%'),
    ('stringer2_position_pct', 'ストリンガー窪み位置2（前縁からの割合）', '%'),
    ('stringer3_position_pct', 'ストリンガー窪み位置3（前縁からの割合）', '%'),
    ('stringer_side_mm', 'ストリンガー窪みの一辺', 'mm'),
    ('leading_edge_width_mm', '前縁穴の短辺', 'mm'),
    ('leading_edge_length_mm', '前縁穴の長辺', 'mm'),
    ('offset_base_mm', 'オフセット（基本）', 'mm'),
    ('offset_wide_mm', 'オフセット（拡大）', 'mm'),
    ('offset_step_clearance_mm', '窪みからオフセット段差までの距離', 'mm'),
    ('offset_te_radius_mm', 'オフセット（後縁半径）', 'mm'),
    ('trailing_distance_mm', '後縁補助線の位置（後縁からの距離）', 'mm'),
    ('default_chord_mm', 'dat直接入力の翼弦長', 'mm'),
)
DAT_BOOL_FIELDS = (
    ('spar_enabled', '桁穴を作成する'),
    ('pipe_enabled', 'アルミパイプ穴を作成する'),
    ('stringer_enabled', 'ストリンガー窪みを作成する'),
    ('offset_enabled', 'オフセット輪郭を作成する'),
)
SURFACE_LABELS = {'upper': '上面', 'lower': '下面', 'both': '両面'}
SURFACE_VALUES = {label: value for value, label in SURFACE_LABELS.items()}
DAT_SURFACE_FIELDS = (
    ('stringer1_surface', '窪み1の配置面'),
    ('stringer2_surface', '窪み2の配置面'),
    ('stringer3_surface', '窪み3の配置面'),
)
DAT_TEXT_FIELDS = (
    ('default_wing_no', 'dat直接入力の翼番号'),
    ('default_master_no', 'dat直接入力のマスター番号'),
)
CLOSURE_MODES = ('sharp', 'straight', 'loft', 'open')


def catalog_for_owner(owner, catalogs, current_path, original_owner):
    """Catalog field value after an owner-team switch.

    The new owner's registered catalog is reloaded; an
    unregistered owner gets an empty field.  The previous
    owner's catalog is never carried over for re-registration
    under the new owner.  Switching back to the original owner
    restores that owner's registration (or the legacy field).
    """
    owner = (owner or '').strip()
    if not owner:
        return ''
    if owner in (catalogs or {}):
        return catalogs[owner] or ''
    if owner == (original_owner or ''):
        return current_path or ''
    return ''


def owner_change_requires_confirmation(original_owner, new_owner):
    return (new_owner or None) != (original_owner or None)


class SettingsDialog(tk.Toplevel):
    def __init__(self, owner, settings, on_save):
        super().__init__(owner)
        self.title('設定')
        self.transient(owner)
        self.on_save = on_save
        self._dat_loaded = settings.dat_master
        self._default_processing_path = settings.default_processing_path
        self._label_catalogs = dict(settings.label_catalogs)
        self._owner_team = settings.team_id
        self._syncing_equal = False

        frame = ttk.Frame(self, padding=16)
        frame.pack(fill='both', expand=True)
        # Save/cancel stay fixed at the bottom however tall a tab's
        # content grows (Issue #93).
        footer = ttk.Frame(frame)
        footer.pack(side='bottom', fill='x', pady=(12, 0))
        self.save_button = ttk.Button(footer, text='保存',
                                      command=self._save)
        if on_save is not None:
            self.save_button.pack(side='right')
        else:
            self.title('チームのルールを編集')
        self.cancel_button = ttk.Button(footer, text='キャンセル',
                                        command=self.destroy)
        if on_save is None:
            self.cancel_button.configure(text='閉じる')
        self.cancel_button.pack(side='right', padx=(0, 6))
        ttk.Label(footer, text='所有チームID').pack(side='left')
        self.team = tk.StringVar(self, value=settings.team_id or '')
        self.team.trace_add('write', self._on_owner_changed)
        ttk.Entry(footer, textvariable=self.team, width=14).pack(side='left', padx=6)
        ttk.Button(footer, text='ルールJSONを書き出す…',
                   command=lambda: self._save(export_rules=True)).pack(side='left')
        tabs = ttk.Notebook(frame)
        tabs.pack(fill='both', expand=True)
        self.tabs = tabs
        balsa = ttk.Frame(tabs, padding=12)
        gcode = ttk.Frame(tabs, padding=12)
        dat = ttk.Frame(tabs, padding=12)
        nesting = ttk.Frame(tabs, padding=12)
        tabs.add(balsa, text='翼の二次構造')
        if on_save is not None:
            tabs.add(gcode, text='G-code準備資料')
        tabs.add(dat, text='マスター生成')
        tabs.add(nesting, text='板取り')

        view_frame = ttk.Frame(balsa)
        view_frame.grid(row=0, column=0, columnspan=4, sticky='w', pady=(0, 6))
        ttk.Label(view_frame, text='図の表示').pack(side='left', padx=(0, 6))
        self.balsa_view = tk.StringVar(self, value='balsa')
        ttk.Radiobutton(view_frame, text='補強用バルサ', value='balsa', variable=self.balsa_view,
                        command=self._change_balsa_view).pack(side='left')
        ttk.Radiobutton(view_frame, text='三角バルサ', value='triangle', variable=self.balsa_view,
                        command=self._change_balsa_view).pack(side='left')
        ttk.Button(view_frame, text='表示リセット',
                   command=self._reset_balsa_view).pack(side='left', padx=(12, 0))
        self._balsa_modes = {}
        balsa_tools = self._build_tools(balsa, self._balsa_modes, 'balsa_preview',
                                        ('fix', 'horizontal', 'vertical',
                                         'parallel', 'perpendicular',
                                         'coincident', 'concentric', 'equal'))
        balsa_tools.grid(row=1, column=0, columnspan=4, sticky='ew', pady=(0, 6))
        self.balsa_fields = {}
        self._balsa_dims_scroll, balsa_dims = self._scrollable_dims(balsa)
        for row, (name, label) in enumerate(BALSA_FIELDS):
            variable = tk.StringVar(self, value='' if getattr(settings.balsa, name) is None else str(getattr(settings.balsa, name)))
            self.balsa_fields[name] = variable
            ttk.Label(balsa_dims, text=label).grid(row=row, column=0, columnspan=2, sticky='w', pady=3, padx=(0, 10))
            ttk.Entry(balsa_dims, textvariable=variable, width=10).grid(row=row, column=2, sticky='e', pady=3)
            ttk.Label(balsa_dims, text='ACI' if name.endswith('_color_aci') else 'mm').grid(row=row, column=3, padx=(6, 0))
            variable.trace_add('write', lambda *_args: self._schedule_preview())
        balsa_dims.columnconfigure(1, weight=1)
        self._balsa_dims_body = self._balsa_dims_scroll
        self._balsa_dims_open = False
        self._balsa_dims_button = ttk.Button(balsa, text='▶ 寸法一覧',
                                             command=self._toggle_balsa_dims)
        self._balsa_dims_button.grid(row=3, column=0, columnspan=4, sticky='w', pady=(0, 6))
        for field_name in ('triangle_upper_distance_mm',
                           'triangle_lower_distance_mm'):
            self.balsa_fields[field_name].trace_add(
                'write', lambda *_args, n=field_name: self._sync_equal_distance(n))
        self.balsa_preview = BalsaPreviewCanvas(balsa, self._current_preview_settings,
                                                self._apply_balsa_change,
                                                width=680, height=300)
        self.balsa_preview.grid(row=2, column=0, columnspan=4, sticky='nsew', pady=(0, 10))
        balsa.rowconfigure(2, weight=1)

        registered = (settings.label_catalogs.get(settings.team_id)
                      if settings.team_id else None)
        self._initial_catalog = (
            registered if registered is not None
            else (settings.balsa.label_catalog_path
                  if not settings.team_id else '') or '')
        self.catalog = tk.StringVar(self, value=self._initial_catalog)
        ttk.Label(balsa, text='所有チームのローカル文字カタログ（任意。'
                  '他チームの生成には使われません）').grid(
                      row=5, columnspan=4, sticky='w', pady=(12, 4))
        ttk.Entry(balsa, textvariable=self.catalog).grid(row=6, column=0, columnspan=2, sticky='ew', padx=(0, 6))
        ttk.Button(balsa, text='選ぶ…', command=self._choose_catalog).grid(row=6, column=2, columnspan=2, sticky='e')
        balsa.columnconfigure(1, weight=1)

        self.emit = tk.BooleanVar(self, value=settings.gcode.emit)
        ttk.Checkbutton(gcode, text='G-code加工準備の確認資料を保存', variable=self.emit).grid(
            row=0, columnspan=3, sticky='w', pady=(0, 10))
        ttk.Label(gcode, text='桁穴円周上の原点側').grid(row=1, column=0, sticky='w', pady=4)
        self.origin = ttk.Combobox(gcode, values=ORIGIN_DIRECTIONS, state='readonly', width=7)
        self.origin.current(0 if settings.gcode.origin_side == -1 else 1)
        self.origin.grid(row=1, column=1, sticky='w', padx=(8, 0), pady=4)
        ttk.Label(gcode, text='NCの保存予定先（任意）').grid(row=2, columnspan=3, sticky='w', pady=(8, 4))
        self.planned_directory = tk.StringVar(self, value=settings.gcode.planned_directory or '')
        ttk.Entry(gcode, textvariable=self.planned_directory).grid(
            row=3, columnspan=2, sticky='ew', padx=(0, 6))
        ttk.Button(gcode, text='選ぶ…', command=self._choose_gcode_folder).grid(row=3, column=2, sticky='e')
        ttk.Label(gcode, text='資料には桁穴原点と輪郭順を記録します。工具経路の確認とNC出力はFusionで行います。',
                  wraplength=450).grid(row=4, columnspan=3, sticky='w', pady=(12, 0))
        gcode.columnconfigure(1, weight=1)

        self.nesting_emit = tk.BooleanVar(self, value=bool(settings.nesting.emit))
        ttk.Checkbutton(nesting, text='一翼分の板取りDXFを出力', variable=self.nesting_emit).grid(
            row=0, columnspan=3, sticky='w', pady=(0, 10))
        self.nesting_fields = {}
        for row, (name, label) in enumerate((
                ('board_width_mm', '板幅'), ('board_length_mm', '板長さ'),
                ('gap_mm', '部品間隔')), start=1):
            variable = tk.StringVar(self, value='' if getattr(settings.nesting, name) is None else str(getattr(settings.nesting, name)))
            self.nesting_fields[name] = variable
            ttk.Label(nesting, text=label).grid(row=row, column=0, sticky='w', pady=4)
            ttk.Entry(nesting, textvariable=variable, width=10).grid(
                row=row, column=1, sticky='w', padx=(8, 0), pady=4)
            ttk.Label(nesting, text='mm').grid(row=row, column=2, padx=(6, 0))
        ttk.Label(nesting, text='三角バルサの個数（1リブあたり）').grid(
            row=4, column=0, sticky='w', pady=4)
        self.nesting_quantity = tk.StringVar(
            self, value='' if settings.nesting.triangle_quantity is None
            else str(settings.nesting.triangle_quantity))
        ttk.Entry(nesting, textvariable=self.nesting_quantity, width=10).grid(
            row=4, column=1, sticky='w', padx=(8, 0), pady=4)
        ttk.Label(nesting, text='一翼分ごとに三角バルサと補強用バルサを板へ配置し、種類別にDXFを出力します。1枚に収まらない場合は板を複数枚使います。',
                  wraplength=450).grid(row=5, columnspan=3, sticky='w', pady=(12, 0))

        dat_view_frame = ttk.Frame(dat)
        dat_view_frame.grid(row=0, column=0, columnspan=4, sticky='w', pady=(0, 6))
        ttk.Label(dat_view_frame, text='図の表示').pack(side='left', padx=(0, 6))
        ttk.Button(dat_view_frame, text='表示リセット',
                   command=self._reset_dat_view).pack(side='left')
        self._dat_modes = {}
        dat_tools = self._build_tools(dat, self._dat_modes, 'preview',
                                      ('fix', 'horizontal', 'vertical',
                                       'parallel', 'perpendicular',
                                       'coincident', 'concentric', 'equal'))
        dat_tools.grid(row=1, column=0, columnspan=4, sticky='ew', pady=(0, 6))
        self.dat_fields = {}
        self.preview = DatPreviewCanvas(dat, self._current_dat_settings,
                                        self._apply_dat_change,
                                        width=680, height=260)
        self.preview.grid(row=2, column=0, columnspan=4, sticky='nsew', pady=(0, 10))
        dat.rowconfigure(2, weight=1)
        dat.columnconfigure(1, weight=1)
        self._dat_dims_scroll, dat_dims = self._scrollable_dims(dat)
        row = 0
        for name, label, unit in DAT_FIELDS:
            variable = tk.StringVar(self, value='' if getattr(settings.dat_master, name) is None else str(getattr(settings.dat_master, name)))
            self.dat_fields[name] = variable
            ttk.Label(dat_dims, text=label).grid(row=row, column=0, columnspan=2, sticky='w', pady=3, padx=(0, 10))
            ttk.Entry(dat_dims, textvariable=variable, width=10).grid(row=row, column=2, sticky='e', pady=3)
            ttk.Label(dat_dims, text=unit).grid(row=row, column=3, padx=(6, 0))
            variable.trace_add('write', lambda *_args: self._schedule_preview())
            row += 1
        self.dat_bool_fields = {}
        for name, label in DAT_BOOL_FIELDS:
            variable = tk.BooleanVar(self, value=bool(getattr(settings.dat_master, name)))
            self.dat_bool_fields[name] = variable
            ttk.Checkbutton(dat_dims, text=label, variable=variable).grid(
                row=row, column=0, columnspan=3, sticky='w', pady=3)
            variable.trace_add('write', lambda *_args: self._schedule_preview())
            row += 1
        self.dat_surface_fields = {}
        for name, label in DAT_SURFACE_FIELDS:
            variable = tk.StringVar(
                self, value=SURFACE_LABELS.get(
                    getattr(settings.dat_master, name), ''))
            self.dat_surface_fields[name] = variable
            ttk.Label(dat_dims, text=label).grid(row=row, column=0, columnspan=2, sticky='w', pady=3, padx=(0, 10))
            ttk.OptionMenu(dat_dims, variable, variable.get(),
                           '', *SURFACE_LABELS.values()).grid(row=row, column=2, sticky='e', pady=3)
            variable.trace_add('write', lambda *_args: self._schedule_preview())
            row += 1
        ttk.Label(dat_dims, text='後縁処理').grid(row=row, column=0, columnspan=2, sticky='w', pady=3, padx=(0, 10))
        self.dat_closure_field = tk.StringVar(self, value=settings.dat_master.closure_mode or '')
        ttk.OptionMenu(dat_dims, self.dat_closure_field,
                       self.dat_closure_field.get(), '', *CLOSURE_MODES).grid(
            row=row, column=2, sticky='e', pady=3)
        self.dat_closure_field.trace_add('write', lambda *_args: self._schedule_preview())
        row += 1
        self.dat_text_fields = {}
        for name, label in DAT_TEXT_FIELDS:
            variable = tk.StringVar(self, value=getattr(settings.dat_master, name))
            self.dat_text_fields[name] = variable
            ttk.Label(dat_dims, text=label).grid(row=row, column=0, columnspan=2, sticky='w', pady=3, padx=(0, 10))
            ttk.Entry(dat_dims, textvariable=variable, width=10).grid(row=row, column=2, sticky='e', pady=3)
            row += 1
        dat_dims.columnconfigure(1, weight=1)
        self._dat_dims_body = self._dat_dims_scroll
        self._dat_dims_open = False
        self._dat_dims_button = ttk.Button(dat, text='▶ 寸法一覧',
                                           command=self._toggle_dat_dims)
        self._dat_dims_button.grid(row=3, column=0, columnspan=4, sticky='w', pady=(0, 6))

        self.bind('<Escape>', lambda event: self.destroy())
        self._bind_dims_scroll(self._balsa_dims_scroll)
        self._bind_dims_scroll(self._dat_dims_scroll)
        # Open large, centred: the figure is the main editing
        # surface, so it gets the space.
        self.update_idletasks()
        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()
        width, height = screen_width * 3 // 4, screen_height * 3 // 4
        self.geometry(f'{width}x{height}'
                      f'+{(screen_width - width) // 2}'
                      f'+{(screen_height - height) // 2}')
        self.minsize(max(480, footer.winfo_reqwidth() + 32), 360)
        # Restore each preview's sketch layer (created entities,
        # constraint records, dimension locks, the equal pair).  A
        # malformed sketch section falls back to an empty layer for
        # that tab instead of blocking the dialog.
        for canvas, key in ((self.preview, 'dat'),
                            (self.balsa_preview, 'balsa')):
            try:
                canvas.import_state(settings.sketch.get(key))
            except ValueError:
                pass
        # Undo/redo shortcuts route to the visible tab's canvas (the
        # canvases' own bindings return 'break', so an event handled
        # there never reaches these).
        self.bind('<Command-z>', self._undo_shortcut)
        self.bind('<Command-Shift-z>', self._redo_shortcut)
        self.bind('<Command-Shift-Z>', self._redo_shortcut)
        self.bind('<Control-z>', self._undo_shortcut)
        self.bind('<Control-Shift-z>', self._redo_shortcut)
        self.bind('<Control-Shift-Z>', self._redo_shortcut)
        self.bind('<Control-y>', self._redo_shortcut)
        # macOS trackpad pinch: Tk never delivers magnification
        # gestures, so a native helper process streams them in (see
        # pinch_helper).  Without the helper, pinch simply stays off.
        self._pinch = None
        try:
            from . import pinch_helper
            helper = pinch_helper.PinchHelper(
                [self.preview, self.balsa_preview])
            if helper.start():
                self._pinch = helper
                self._poll_pinch()
        except Exception:
            self._pinch = None
        self.grab_set()

    def _poll_pinch(self):
        if self._pinch is None or not self.winfo_exists():
            return
        self._pinch.poll()
        self.after(50, self._poll_pinch)

    def destroy(self):
        if getattr(self, '_pinch', None) is not None:
            self._pinch.stop()
            self._pinch = None
        super().destroy()

    def _active_canvas(self):
        try:
            tab = self.tabs.tab(self.tabs.select(), 'text')
        except tk.TclError:
            return self.preview
        return self.balsa_preview if tab == '翼の二次構造' else self.preview

    def _undo_shortcut(self, event=None):
        canvas = self._active_canvas()
        if canvas._edit_window is not None:
            return 'break'
        canvas.undo()
        return 'break'

    def _redo_shortcut(self, event=None):
        canvas = self._active_canvas()
        if canvas._edit_window is not None:
            return 'break'
        canvas.redo()
        return 'break'

    def _scrollable_dims(self, parent):
        """A vertically scrollable container for a dimension list.

        The list keeps its natural height inside a canvas with a
        scrollbar, so expanding it never pushes the dialog footer
        off screen (Issue #93).  Returns (container, body).
        """
        container = ttk.Frame(parent)
        canvas = tk.Canvas(container, height=210, highlightthickness=0,
                           takefocus=True)
        scrollbar = ttk.Scrollbar(container, orient='vertical',
                                  command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side='left', fill='both', expand=True)
        scrollbar.pack(side='right', fill='y')
        body = ttk.Frame(canvas)
        window = canvas.create_window((0, 0), window=body, anchor='nw')

        def _resize(_event=None):
            canvas.configure(scrollregion=canvas.bbox('all'))
            canvas.itemconfigure(window, width=canvas.winfo_width())

        body.bind('<Configure>', _resize)
        canvas.bind('<Configure>', _resize)
        for sequence, fraction in (('<Up>', -1), ('<Down>', 1),
                                   ('<Prior>', -5), ('<Next>', 5)):
            canvas.bind(sequence,
                        lambda _e, c=canvas, f=fraction:
                        c.yview_scroll(f, 'units'))
        canvas.bind('<Home>', lambda _e, c=canvas: c.yview_moveto(0.))
        canvas.bind('<End>', lambda _e, c=canvas: c.yview_moveto(1.))
        container.canvas = canvas
        container.body = body
        return container, body

    def _bind_dims_scroll(self, container):
        canvas = container.canvas

        def wheel(event):
            delta = getattr(event, 'delta', 0)
            if delta:
                canvas.yview_scroll(-1 if delta > 0 else 1, 'units')
            return 'break'

        def walk(widget):
            widget.bind('<MouseWheel>', wheel, add='+')
            widget.bind('<Button-4>',
                        lambda _e: canvas.yview_scroll(-1, 'units'),
                        add='+')
            widget.bind('<Button-5>',
                        lambda _e: canvas.yview_scroll(1, 'units'),
                        add='+')
            for child in widget.winfo_children():
                walk(child)

        walk(container.body)

    def _toggle_balsa_dims(self):
        if self._balsa_dims_open:
            self._balsa_dims_body.grid_remove()
            self._balsa_dims_button.config(text='▶ 寸法一覧')
            self._balsa_dims_open = False
        else:
            self._balsa_dims_body.grid(row=4, column=0, columnspan=4,
                                       sticky='nsew', pady=(0, 6))
            self._balsa_dims_button.config(text='▼ 寸法一覧')
            self._balsa_dims_open = True

    def _toggle_dat_dims(self):
        if self._dat_dims_open:
            self._dat_dims_body.grid_remove()
            self._dat_dims_button.config(text='▶ 寸法一覧')
            self._dat_dims_open = False
        else:
            self._dat_dims_body.grid(row=4, column=0, columnspan=4,
                                     sticky='nsew', pady=(0, 6))
            self._dat_dims_button.config(text='▼ 寸法一覧')
            self._dat_dims_open = True

    def _change_balsa_view(self):
        self.balsa_preview.set_view(self.balsa_view.get())

    def _reset_balsa_view(self):
        self.balsa_preview.reset_view()

    def _reset_dat_view(self):
        self.preview.reset_view()

    _CONSTRAINT_LABELS = {'fix': '固定', 'horizontal': '水平',
                          'vertical': '垂直', 'parallel': '平行',
                          'perpendicular': '直交', 'coincident': '一致',
                          'concentric': '同心', 'equal': '等号'}

    def _icon_for(self, key):
        icons = getattr(self, '_tool_icons', None)
        if icons is None:
            icons = self._tool_icons = {}
        if key not in icons:
            icons[key] = _tool_icon(_ICON_DRAWS[key[1]])
        return icons[key]

    def _build_tools(self, parent, store, canvas_attr, constraint_names):
        """The 作成/拘束 toolbar row for one preview tab.

        Each tool is an icon push button in the Fusion style with
        its name captioned underneath; the armed tool's button stays
        pressed, arming one tool disarms the others, and pressing
        the armed tool again disarms it.  The canvas receives the
        armed tool as its mode."""
        frame = ttk.Frame(parent)
        caption_font = tkfont.nametofont('TkDefaultFont').copy()
        caption_font.configure(size=10)
        self._caption_font = caption_font
        # The toolbar can be wider than the tab, so it sits in a
        # horizontally scrolling canvas with a scrollbar underneath;
        # wheel and trackpad scrolls over the toolbar move it too.
        scroll_canvas = tk.Canvas(frame, highlightthickness=0, height=56)
        scrollbar = ttk.Scrollbar(frame, orient='horizontal',
                                  command=scroll_canvas.xview)
        scroll_canvas.configure(xscrollcommand=scrollbar.set,
                                xscrollincrement=24)
        scroll_canvas.pack(fill='x', expand=True)
        scrollbar.pack(fill='x')
        inner = ttk.Frame(scroll_canvas)
        scroll_canvas.create_window((0, 0), window=inner, anchor='nw')
        scroll_state = {'fits': True}

        def sync_scrollregion(event=None):
            bbox = scroll_canvas.bbox('all')
            scroll_canvas.configure(scrollregion=bbox)
            height = inner.winfo_reqheight()
            if int(scroll_canvas.cget('height')) != height:
                scroll_canvas.configure(height=height)
            fits = (bbox is None
                    or (bbox[2] - bbox[0]) <= scroll_canvas.winfo_width())
            scroll_state['fits'] = fits
            if fits:
                # Everything is visible: no scrolling, and the view
                # returns to the start.
                scroll_canvas.xview_moveto(0)
                scrollbar.state(['disabled'])
            else:
                scrollbar.state(['!disabled'])
        inner.bind('<Configure>', sync_scrollregion)
        scroll_canvas.bind('<Configure>', sync_scrollregion)

        def scroll_wheel(event):
            if scroll_state['fits']:
                return 'break'
            if getattr(event, 'num', None) == 4:
                step = -1
            elif getattr(event, 'num', None) == 5:
                step = 1
            else:
                step = -1 if getattr(event, 'delta', 0) > 0 else 1
            scroll_canvas.xview_scroll(step, 'units')
            return 'break'

        def scroll_touchpad_d(d_text):
            # Bound at the Tcl level so the value consumed is exactly
            # %D (tkinter's event.delta does not reliably carry the
            # TouchpadScroll delta).  %D follows the content: a
            # right-to-left swipe gives negative dx (measured on the
            # target Mac), and revealing the hidden right side means
            # scrolling the view by +1 then.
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
            amount = dx if dx else dy
            if amount and not scroll_state['fits']:
                scroll_canvas.xview_scroll(
                    1 if amount < 0 else -1, 'units')

        ttk.Label(inner, text='作成:').pack(side='left', padx=(0, 6))
        for kind, label in (('line', '直線'), ('circle', '円'),
                            ('rect', '長方形')):
            key = ('create', kind)
            cell = ttk.Frame(inner)
            button = ttk.Button(
                cell, image=self._icon_for(key),
                command=lambda k=key: self._mode_button(
                    store, canvas_attr, k))
            button.pack()
            ttk.Label(cell, text=label, font=caption_font).pack()
            cell.pack(side='left', padx=1)
            store[key] = button
        ttk.Label(inner, text='拘束:').pack(side='left', padx=(12, 6))
        for name in constraint_names:
            key = ('constraint', name)
            cell = ttk.Frame(inner)
            button = ttk.Button(
                cell, image=self._icon_for(key),
                command=lambda k=key: self._mode_button(
                    store, canvas_attr, k))
            button.pack()
            ttk.Label(cell, text=self._CONSTRAINT_LABELS[name],
                      font=caption_font).pack()
            cell.pack(side='left', padx=1)
            store[key] = button
        ttk.Button(inner, text='選択を削除',
                   command=lambda: getattr(self, canvas_attr)
                   .delete_selected()).pack(side='left', padx=(12, 0))

        try:
            touch_command = frame.register(scroll_touchpad_d)
        except tk.TclError:
            touch_command = None

        def bind_scroll(widget):
            widget.bind('<MouseWheel>', scroll_wheel)
            widget.bind('<Button-4>', scroll_wheel)
            widget.bind('<Button-5>', scroll_wheel)
            if touch_command is not None:
                try:
                    widget.tk.call('bind', widget, '<TouchpadScroll>',
                                   f'{touch_command} %D')
                except tk.TclError:
                    pass  # Tk 8.6 has no TouchpadScroll event type
            for child in widget.winfo_children():
                bind_scroll(child)
        bind_scroll(scroll_canvas)
        return frame

    def _mode_button(self, store, canvas_attr, key):
        canvas = getattr(self, canvas_attr)
        if canvas._mode == key:
            store[key].state(['!pressed'])
            canvas.set_mode(None)
            return
        for button in store.values():
            button.state(['!pressed'])
        store[key].state(['pressed'])
        canvas.set_mode(key)

    def _sync_equal_distance(self, changed):
        # While the Equal constraint binds the triangle distances, a
        # direct field edit of one drives the other, as canvas edits do.
        if self._syncing_equal or not self.balsa_preview.equal_active():
            return
        other = ('triangle_lower_distance_mm'
                 if changed == 'triangle_upper_distance_mm'
                 else 'triangle_upper_distance_mm')
        value = self.balsa_fields[changed].get()
        if self.balsa_fields[other].get() == value:
            return
        self._syncing_equal = True
        try:
            self.balsa_fields[other].set(value)
        finally:
            self._syncing_equal = False

    def _dat_values(self):
        """All master-generation values: the loaded settings overlaid
        with every widget on the tab, so fields without a numeric
        entry (switches, surfaces, names) survive a save."""
        values = {item.name: getattr(self._dat_loaded, item.name)
                  for item in fields(DatMasterSettings)}
        labels = {name: label for name, label, unit in DAT_FIELDS}
        for name, variable in self.dat_fields.items():
            if not variable.get().strip():
                values[name] = None
                continue
            try:
                values[name] = float(variable.get())
            except ValueError as error:
                raise ValueError(
                    f'{labels.get(name, name)}を数値で入力してください。') from error
        for name, variable in self.dat_bool_fields.items():
            values[name] = bool(variable.get())
        for name, variable in self.dat_surface_fields.items():
            if variable.get() not in SURFACE_VALUES:
                values[name] = None
                continue
            values[name] = SURFACE_VALUES[variable.get()]
        if self.dat_closure_field.get() not in CLOSURE_MODES:
            raise ValueError(
                '後縁処理が未入力です。処理設定は全項目の入力が必要です。')
        values['closure_mode'] = self.dat_closure_field.get()
        for name, variable in self.dat_text_fields.items():
            values[name] = variable.get()
        missing = DatMasterSettings(**values).missing_fields()
        if missing:
            labels.update(DAT_SURFACE_FIELDS)
            raise ValueError('未入力の項目があります。' + '、'.join(
                labels.get(name, name) for name in missing))
        return values

    def _current_dat_settings(self):
        try:
            return DatMasterSettings(**self._dat_values())
        except ValueError:
            return None

    def _current_balsa_settings(self):
        try:
            values = {name: (int(float(variable.get()))
                             if name.endswith('_color_aci')
                             and float(variable.get()).is_integer()
                             else float(variable.get()))
                      for name, variable in self.balsa_fields.items()}
            return BalsaSettings(**values,
                                 label_catalog_path=self.catalog.get().strip() or None)
        except ValueError:
            return None

    def _current_preview_settings(self):
        balsa = self._current_balsa_settings()
        if balsa is None:
            return None
        dat = self._current_dat_settings()
        if dat is None:
            return None
        return (dat, balsa)

    def _apply_dat_change(self, name, value):
        text = f'{value:.2f}'.rstrip('0').rstrip('.')
        self.dat_fields[name].set(text or '0')

    def _apply_balsa_change(self, name, value):
        text = f'{value:.2f}'.rstrip('0').rstrip('.')
        self.balsa_fields[name].set(text or '0')

    def _schedule_preview(self):
        self.after_idle(self._refresh_preview)

    def _refresh_preview(self):
        for canvas in (getattr(self, 'preview', None),
                       getattr(self, 'balsa_preview', None)):
            if canvas is not None:
                try:
                    canvas.redraw()
                except tk.TclError:
                    pass

    def _on_owner_changed(self, *_args):
        catalog = getattr(self, 'catalog', None)
        if catalog is None:
            return
        catalog.set(catalog_for_owner(
            self.team.get(), self._label_catalogs,
            self._initial_catalog, self._owner_team))

    def _choose_catalog(self):
        path = filedialog.askopenfilename(parent=self, title='ローカル文字カタログ（任意）を選択',
                                          filetypes=[('JSON', '*.json')])
        if path:
            self.catalog.set(path)

    def _choose_gcode_folder(self):
        path = filedialog.askdirectory(parent=self, title='NCの保存予定先を選択', mustexist=True)
        if path:
            self.planned_directory.set(path)

    def _save(self, *, export_rules=False):
        try:
            if export_rules and not self.team.get().strip():
                raise ValueError('チームIDを入力してください。')
            values = {}
            for name, label in BALSA_FIELDS:
                if not self.balsa_fields[name].get().strip():
                    raise ValueError(
                        f'{label}が未入力です。'
                        '処理設定は全項目の入力が必要です。')
                try:
                    number = float(self.balsa_fields[name].get())
                    values[name] = (int(number)
                                    if name.endswith('_color_aci')
                                    and number.is_integer() else number)
                except ValueError as error:
                    raise ValueError(f'{label}を数値で入力してください。') from error
            catalog_path = self.catalog.get().strip() or None
            balsa = BalsaSettings(**values,
                                  label_catalog_path=catalog_path)
            if catalog_path:
                # Check the reusable catalog before saving a reference to it.
                _ = balsa.label_catalog
            gcode = GCodeSettings(emit=self.emit.get(), origin_side=(-1, 1)[self.origin.current()],
                                  planned_directory=self.planned_directory.get().strip() or None)
            dat_master = DatMasterSettings(**self._dat_values())
            nesting_values = {}
            for name, label in (('board_width_mm', '板幅'), ('board_length_mm', '板長さ'),
                                ('gap_mm', '部品間隔')):
                raw = self.nesting_fields[name].get().strip()
                if not raw:
                    if self.nesting_emit.get():
                        raise ValueError(
                            f'{label}が未入力です。板取りを出力する場合は'
                            '全項目の入力が必要です。')
                    nesting_values[name] = None
                    continue
                try:
                    nesting_values[name] = float(raw)
                except ValueError as error:
                    raise ValueError(f'{label}をmm単位の数値で入力してください。') from error
            raw_quantity = self.nesting_quantity.get().strip()
            if not raw_quantity:
                if self.nesting_emit.get():
                    raise ValueError(
                        '三角バルサの個数が未入力です。板取りを出力する'
                        '場合は全項目の入力が必要です。')
                quantity = None
            else:
                try:
                    quantity = int(raw_quantity)
                except ValueError as error:
                    raise ValueError('三角バルサの個数を整数で入力してください。') from error
            nesting = NestingSettings(emit=self.nesting_emit.get(),
                                      triangle_quantity=quantity, **nesting_values)
            sketch = {'dat': self.preview.export_state(),
                      'balsa': self.balsa_preview.export_state()}
            owner = self.team.get().strip() or None
            if not export_rules and owner_change_requires_confirmation(
                    self._owner_team, owner):
                # Manufacturing settings entered for the previous
                # owner are not silently transferred.
                if not messagebox.askyesno(
                        '所有チームの変更',
                        '所有チームが変更されています。現在の製作設定を'
                        '新しい所有チームの設定として保存しますか。'
                        '文字カタログは新しい所有チームの登録だけが'
                        '使われます。', parent=self):
                    return
            catalogs = dict(self._label_catalogs)
            if owner is not None:
                # Register the catalog under the owner team only;
                # the shared balsa settings carry no catalog path.
                if catalog_path:
                    catalogs[owner] = catalog_path
                else:
                    catalogs.pop(owner, None)
                balsa = BalsaSettings(**values)
            settings = Settings(
                balsa, gcode, dat_master, sketch, nesting=nesting,
                default_processing_path=self._default_processing_path,
                team_id=owner, label_catalogs=catalogs)
            if export_rules:
                # A team rule never contains a local catalog path.
                settings = Settings(
                    BalsaSettings(**values), gcode, dat_master, sketch,
                    nesting=nesting)
                path = filedialog.asksaveasfilename(
                    parent=self, title='チームのルールを保存', initialfile='processing.local.json',
                    defaultextension='.json', filetypes=[('JSON', '*.json')])
                if path:
                    save_team_rules(Path(path), settings, self.team.get())
                    messagebox.showinfo('保存完了', '生成時に形状とこのJSONを一緒に選択してください。', parent=self)
                return
            self.on_save(settings)
        except (OSError, ValueError) as error:
            messagebox.showerror('設定を保存できません', str(error), parent=self)
            return
        self.destroy()
