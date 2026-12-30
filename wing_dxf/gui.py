"""Desktop launcher for the local wing DXF generator."""

import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from dataclasses import dataclass, field, replace
from tkinter import filedialog, font, messagebox, ttk
from typing import Optional

import wing_dxf
from wing_dxf._publish import ArchiveError
from wing_dxf.balsa_settings import BalsaSettings
from wing_dxf.dat_master import DatMasterSettings
from wing_dxf.export import (export_wings, read_entities,
                             _input_files, _unique_object)
from wing_dxf.adapters import parse_processing_settings
from wing_dxf.nesting import NestingSettings
from wing_dxf.gcode_settings import GCodeSettings
from wing_dxf.gui_settings import SettingsDialog
from wing_dxf.settings import (Settings, inputs_with_registered_default,
                               load_settings, save_settings, settings_path)


APP_NAME = '翼DXF'
SAMPLE = Path(wing_dxf.__file__).with_name('examples') / 'sample-rib-07.csv'
INPUT_HINT = ('形状データ（CSV／JSON／dat）と処理設定JSON（統合／リブ生成／'
              '三角バルサ生成／補強用バルサ生成）を別々に追加できます。'
              'チーム用ルール使用時は、TeamID／identity.team の明示、'
              'または入力一覧JSONによる所属指定が必要です。'
              'フォルダも追加できます。')


@dataclass
class RunResult:
    elapsed: float
    folder: Optional[Path] = None
    wings: int = 0
    files: int = 0
    errors: list[dict] = field(default_factory=list)
    preparation_files: int = 0
    master_files: int = 0
    nesting_files: int = 0
    notices: list[str] = field(default_factory=list)

    @property
    def summary(self):
        if self.folder is None:
            outcome = 'DXFを保存できませんでした'
        else:
            outcome = (f'{self.wings} リブ・DXF '
                       f'{self.files + self.master_files + self.nesting_files} 件'
                       f'（個別 {self.files} 件・マスター '
                       f'{self.master_files} 件・板取り '
                       f'{self.nesting_files} 件）を保存しました')
            if self.preparation_files:
                outcome += (f'（G-codeは準備資料まで '
                            f'{self.preparation_files} 件、NC生成なし）')
        if self.errors:
            outcome += f'　要確認 {len(self.errors)} 件'
        return f'{outcome}　{self.elapsed:.2f} 秒'


def _generate(inputs, parent, settings, completed):
    started = time.perf_counter()
    try:
        if not parent.is_dir():
            raise OSError(f'選択した保存先が見つかりません。{parent}')
        diagnostics = []
        folder, wings, errors = export_wings(
            inputs, parent / APP_NAME,
            balsa_settings=replace(settings.balsa),
            gcode_settings=settings.gcode,
            dat_settings=settings.dat_master,
            nesting_settings=settings.nesting,
            label_catalogs=dict(settings.label_catalogs),
            settings_team=settings.team_id,
            diagnostics_out=diagnostics)
        counts = {}
        # Local detailed notices for this screen; the shared
        # manifest carries only the allowlisted form.
        notices = diagnostics[0]['notices'] if diagnostics else []
        if folder is not None:
            try:
                manifest = json.loads(
                    (folder / 'manifest.json').read_text(encoding='utf-8'))
                counts = manifest.get('counts', {})
            except (OSError, ValueError):
                pass
        result = RunResult(
            time.perf_counter() - started, folder, len(wings),
            counts.get('part_dxf',
                       sum(len(wing['outputs']) for wing in wings)),
            errors,
            counts.get('gcode_preparations',
                       sum('gcode_preparation' in wing for wing in wings)),
            master_files=counts.get(
                'master_dxf',
                sum('master_dxf' in wing for wing in wings)),
            nesting_files=counts.get('nesting_dxf', 0),
            notices=notices)
    except (OSError, ValueError, ArchiveError) as error:
        result = RunResult(time.perf_counter() - started, errors=[{'message': str(error)}])
    except Exception as error:
        result = RunResult(time.perf_counter() - started,
                           errors=[{'message': f'{type(error).__name__}  {error}'}])
    completed.put(result)


def format_error_lines(errors):
    """Result-pane lines for errors, expanding pipe-hole traces.

    Even when no output folder was produced (all rows refused),
    the specified value, the rejected candidate, the input line
    and the interference warnings stay visible (Issue #98).
    """
    lines = []
    for error in errors:
        location = '　'.join(error[key] for key in ('rib', 'stage')
                             if key in error)
        parts = [location, error.get('input'), error['message']]
        trace = error.get('pipe_hole')
        if trace:
            specified = trace.get('specified_offset_mm')
            if specified:
                parts.append(
                    f"アルミパイプ穴 指定 X={specified['x']:.3f} mm、"
                    f"Y={specified['y']:.3f} mm"
                    + (f"（{trace['line']}行目）"
                       if trace.get('line') is not None else ''))
            candidate = trace.get('rejected_candidate_offset_mm')
            if candidate:
                # Interference is named as the cause only when the
                # row was actually refused for interference; a
                # Simplex shortage is not a hole interference
                # (Issue #102).
                cause = trace.get('refusal_cause')
                if cause is None:
                    cause = ('interference' if any(
                        'アルミパイプ穴' in warning
                        and '干渉' in warning
                        for warning in trace.get('warnings') or [])
                        else 'other')
                suffix = ('干渉のため未採用' if cause == 'interference'
                          else '未採用')
                parts.append(
                    f"拒否した候補 X={candidate['x']:.3f} mm、"
                    f"Y={candidate['y']:.3f} mm（{suffix}）")
            if trace.get('outcome') == 'failed':
                parts.append('このリブは出力されていません。')
            final = trace.get('final_offset_mm')
            if final:
                parts.append(
                    f"最終 X={final['x']:.3f} mm、Y={final['y']:.3f} mm")
            parts.extend(trace.get('warnings') or [])
        lines.append('\n'.join(filter(None, parts)))
    return lines


class WingDXF(tk.Tk):
    def __init__(self, settings_file=None):
        super().__init__()
        self.title(APP_NAME)
        self.inputs = ()
        self.destination_parent = None
        self.result = None
        self.running = False
        self.completed = queue.SimpleQueue()
        self.settings_file = settings_path() if settings_file is None else settings_file
        self.settings_error = None
        try:
            self.settings = load_settings(self.settings_file)
        except (OSError, ValueError) as error:
            self.settings = Settings()
            self.settings_error = str(error)

        content = ttk.Frame(self, padding=22)
        content.grid(sticky='nsew')
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        content.columnconfigure(0, weight=1)
        content.rowconfigure(4, weight=1)

        self.heading_font = font.nametofont('TkHeadingFont').copy()
        self.heading_font.configure(size=24, weight='bold')
        header = ttk.Frame(content)
        header.grid(row=0, sticky='ew')
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text=APP_NAME, font=self.heading_font).grid(row=0, column=0, sticky='w')
        self.edit_settings = ttk.Button(header, text='設定…', command=self._open_settings)
        self.edit_rules = ttk.Button(header, text='ルールJSONを編集…', command=self._edit_rules)
        self.edit_rules.grid(row=0, column=1, padx=6)
        self.edit_settings.grid(row=0, column=2, sticky='e')
        ttk.Label(content, text='補強用バルサ・三角バルサ・CNCリブのDXFを生成').grid(
            row=1, sticky='w', pady=(2, 18))

        source = ttk.Labelframe(content, text='マスター入力', padding=10)
        source.grid(row=2, sticky='ew')
        source.columnconfigure(0, weight=1)

        choices = ttk.Frame(source)
        choices.grid(sticky='ew')
        choices.columnconfigure(3, weight=1)
        self.pick_files = ttk.Button(choices, text='ファイルを追加…', command=self._choose_files)
        self.pick_files.grid(row=0, column=0, padx=(0, 6), sticky='w')
        self.pick_folder = ttk.Button(choices, text='フォルダを追加…', command=self._choose_folder)
        self.pick_folder.grid(row=0, column=1, padx=(0, 6), sticky='w')
        self.clear_inputs = ttk.Button(choices, text='クリア', command=lambda: self._set_inputs([]))
        self.clear_inputs.grid(row=0, column=2, sticky='w')
        self.clear_inputs.state(['disabled'])
        self.pick_sample = ttk.Button(choices, text='合成サンプルを使う',
                                      command=lambda: self._set_inputs([SAMPLE], sample=True))
        self.pick_sample.grid(row=0, column=3, sticky='e')
        self.input_text = self._text_area(source, row=1, height=3, top=8)
        self._set_text(self.input_text, INPUT_HINT)
        registered = ttk.Frame(source)
        registered.grid(row=2, sticky='ew', pady=(8, 0))
        registered.columnconfigure(0, weight=1)
        self.default_processing_label = ttk.Label(registered, wraplength=420)
        self.default_processing_label.grid(row=0, column=0, sticky='w')
        self.register_default = ttk.Button(
            registered, text='処理設定JSONを登録…',
            command=self._register_default_processing)
        self.register_default.grid(row=0, column=1, padx=(6, 0), sticky='e')
        self.clear_default = ttk.Button(
            registered, text='登録解除', command=self._clear_default_processing)
        self.clear_default.grid(row=0, column=2, padx=(6, 0), sticky='e')
        self._refresh_default_processing_label()

        actions = ttk.Frame(content)
        actions.grid(row=3, sticky='ew', pady=14)
        actions.columnconfigure(1, weight=1)
        self.generate = ttk.Button(actions, text='一括生成…', command=self._choose_output)
        self.generate.grid(row=0, column=0, sticky='w')
        self.generate.state(['disabled'])
        self.progress = ttk.Progressbar(actions, mode='indeterminate', length=115)
        self.progress.grid(row=0, column=1, sticky='w', padx=12)
        self.progress.grid_remove()
        self.open_output = ttk.Button(actions, text='出力フォルダを開く', command=self._show_output)
        self.open_output.grid(row=0, column=2, sticky='e')
        self.open_output.state(['disabled'])

        results = ttk.Labelframe(content, text='実行結果', padding=10)
        results.grid(row=4, sticky='nsew')
        results.columnconfigure(0, weight=1)
        results.rowconfigure(1, weight=1)
        self.status = ttk.Label(results, wraplength=590)
        self.status.grid(sticky='w')
        self.output_text = self._text_area(results, row=1, height=4, top=6)
        if self.settings_error:
            self.status.configure(text='保存済みの設定を確認してください。')
            self._set_text(self.output_text, self.settings_error)

        self.protocol('WM_DELETE_WINDOW', self._close)
        if sys.platform == 'darwin':
            self.createcommand('::tk::mac::Quit', self._close)
        self.update_idletasks()
        self.minsize(self.winfo_reqwidth(), self.winfo_reqheight())
        self.geometry(f'{max(660, self.winfo_reqwidth())}x{max(425, self.winfo_reqheight())}')

    @staticmethod
    def _text_area(parent, row, height, top):
        frame = ttk.Frame(parent)
        frame.grid(row=row, sticky='nsew', pady=(top, 0))
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        text = tk.Text(frame, height=height, width=45, wrap='char', relief='flat', borderwidth=0,
                       padx=6, pady=4, state='disabled', font='TkTextFont')
        text.grid(sticky='nsew')
        scroll = ttk.Scrollbar(frame, orient='vertical', command=text.yview)
        scroll.grid(row=0, column=1, sticky='ns')
        text.configure(yscrollcommand=scroll.set)
        return text

    @staticmethod
    def _set_text(widget, text):
        widget.configure(state='normal')
        widget.delete('1.0', 'end')
        widget.insert('1.0', text)
        widget.configure(state='disabled')

    def _choose_files(self):
        selected = filedialog.askopenfilenames(
            parent=self, title='形状データ／処理設定JSON（統合・リブ・三角バルサ・補強用バルサ）を選択',
            filetypes=[('形状データ・処理設定（CSV／JSON／dat）', ('*.csv', '*.json', '*.dat'))])
        if selected:
            self._add_inputs(self.tk.splitlist(selected))

    def _choose_folder(self):
        selected = filedialog.askdirectory(parent=self, title='翼マスターをまとめたフォルダを選択', mustexist=True)
        if selected:
            self._add_inputs([selected])

    def _add_inputs(self, paths):
        self._set_inputs((*self.inputs, *map(Path, paths)))

    def _set_inputs(self, paths, *, sample=False):
        self.inputs = tuple(dict.fromkeys(map(Path, paths)))
        display = 'デモ番翼-7リブ（CSVサンプル）' if sample else '\n'.join(map(str, self.inputs))
        self._set_text(self.input_text, display or INPUT_HINT)
        self.clear_inputs.state(['!disabled' if self.inputs else 'disabled'])
        self.generate.state(['!disabled' if self.inputs and self.settings_error is None else 'disabled'])

    def _refresh_default_processing_label(self):
        path = self.settings.default_processing_path
        self.default_processing_label.configure(
            text=(f'登録済みの処理設定JSON: {path}'
                  if path else '登録済みの処理設定JSON: なし'))
        self.clear_default.state(['!disabled' if path else 'disabled'])

    def _register_default_processing(self):
        path = filedialog.askopenfilename(
            parent=self, title='デフォルトにする処理設定JSONを選択',
            filetypes=[('JSON', '*.json')])
        if not path:
            return
        try:
            data = json.loads(Path(path).read_bytes(),
                              object_pairs_hook=_unique_object)
            if parse_processing_settings(data) is None:
                raise ValueError('処理設定JSONを選択してください。')
        except (OSError, TypeError, ValueError) as error:
            messagebox.showerror('登録できません', str(error), parent=self)
            return
        self.settings = replace(self.settings,
                                default_processing_path=str(Path(path)))
        save_settings(self.settings_file, self.settings)
        self._refresh_default_processing_label()
        self.status.configure(
            text='処理設定JSONを登録しました。次回以降も毎回使われます。'
                 'チーム用ルールの場合は所属が一致する入力だけが'
                 '生成されます。')

    def _clear_default_processing(self):
        self.settings = replace(self.settings, default_processing_path=None)
        save_settings(self.settings_file, self.settings)
        self._refresh_default_processing_label()
        self.status.configure(text='処理設定JSONの登録を解除しました。')

    def _edit_rules(self):
        path = filedialog.askopenfilename(
            parent=self, title='チームのルールJSONを選択', filetypes=[('JSON', '*.json')])
        if not path:
            return
        try:
            data = json.loads(Path(path).read_bytes(), object_pairs_hook=_unique_object)
            rules = parse_processing_settings(data)
            if not rules or not rules.team:
                raise ValueError('チームIDのあるルールJSONを選択してください。')
            settings = Settings(balsa=BalsaSettings(**rules.balsa),
                                dat_master=DatMasterSettings(**rules.design),
                                nesting=rules.nesting)
        except (OSError, TypeError, ValueError) as error:
            messagebox.showerror('ルールを開けません', str(error), parent=self)
            return
        dialog = SettingsDialog(self, settings, None)
        dialog.team.set(rules.team)

    def _open_settings(self):
        SettingsDialog(self, self.settings, self._save_settings)

    def _save_settings(self, settings):
        save_settings(self.settings_file, settings)
        self.settings = settings
        self._refresh_default_processing_label()
        if self.settings_error is not None:
            self.settings_error = None
            self.status.configure(text='設定を保存しました。')
            self._set_text(self.output_text, '')
        self.generate.state(['!disabled' if self.inputs else 'disabled'])

    def _choose_output(self):
        selected = filedialog.askdirectory(
            parent=self, title='一括出力の保存先を選択', mustexist=True,
            initialdir=str(self.destination_parent or Path.home()))
        if selected:
            self._start_export(Path(selected))

    def _start_export(self, parent):
        self.destination_parent = parent
        self.running = True
        self.result = None
        for button in (self.edit_rules, self.edit_settings, self.pick_files, self.pick_folder, self.pick_sample,
                       self.clear_inputs, self.generate, self.open_output,
                       self.register_default, self.clear_default):
            button.state(['disabled'])
        self.status.configure(text='DXFを生成しています…')
        self._set_text(self.output_text, '')
        self.progress.grid()
        self.progress.start(65)
        inputs = inputs_with_registered_default(
            self.inputs, self.settings.default_processing_path)
        threading.Thread(target=_generate, args=(inputs, parent, self.settings, self.completed)).start()
        self.after(50, self._poll_export)

    def _poll_export(self):
        try:
            result = self.completed.get_nowait()
        except queue.Empty:
            self.after(50, self._poll_export)
            return
        self.running = False
        self.result = result
        self.progress.stop()
        self.progress.grid_remove()
        for button in (self.edit_rules, self.edit_settings, self.pick_files, self.pick_folder, self.pick_sample,
                       self.clear_inputs, self.generate, self.register_default):
            button.state(['!disabled'])
        self._refresh_default_processing_label()
        self.status.configure(text=result.summary)
        lines = [str(result.folder)] if result.folder else []
        if result.folder:
            self.open_output.state(['!disabled'])
        lines.extend(result.notices)
        lines.extend(format_error_lines(result.errors))
        self._set_text(self.output_text, '\n\n'.join(lines))

    def _show_output(self):
        path = self.result.folder
        try:
            if os.name == 'nt':
                os.startfile(path)
            else:
                opener = 'open' if sys.platform == 'darwin' else 'xdg-open'
                subprocess.Popen([opener, str(path)])
        except OSError as error:
            messagebox.showerror(APP_NAME, str(error), parent=self)

    def _close(self):
        if self.running:
            self.iconify()
        else:
            self.destroy()


def _self_test_manifest_hashes(manifest, folder, selections):
    """Verify self-test outputs from the shared manifest.

    The shared manifest carries only input_index, never an input
    path.  Map it back through the same local enumeration (folder
    scan order and duplicate removal) that assigned the numbers,
    so the CSV/JSON identity comes from local knowledge only.
    """
    files = list(_input_files(selections, [], []))
    hashes = {}
    for wing in manifest['wings']:
        index = wing['input_index']
        if not 1 <= index <= len(files):
            raise RuntimeError(f'Invalid input_index {index}')
        file_type = files[index - 1].suffix.removeprefix('.').lower()
        if file_type in hashes:
            raise RuntimeError(f'Duplicate {file_type} wing in self-test')
        group = {}
        for output in wing['outputs']:
            data = (folder / output['path']).read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if not read_entities(data) or digest != output['sha256']:
                raise RuntimeError(f'Invalid DXF {output["path"]}')
            group[output['kind']] = digest
        prep = wing['gcode_preparation']
        report = (folder / prep['path']).read_bytes()
        if prep['status'] != 'preparation_only' or prep['sha256'] != hashlib.sha256(report).hexdigest():
            raise RuntimeError('Invalid G-code preparation report')
        hashes[file_type] = group
    if sorted(hashes) != ['csv', 'json']:
        raise RuntimeError(f'Self-test wings are not csv+json: {sorted(hashes)}')
    return hashes


def _self_test():
    """Read both bundled master formats through the frozen app and verify disk output."""
    with tempfile.TemporaryDirectory(prefix='翼DXF確認-') as temporary:
        root = Path(temporary)
        preferences = root / '設定' / 'settings.json'
        # No built-in defaults exist; the self-test runs on the
        # fictional processing settings bundled in example.json.
        processing = json.loads(
            (SAMPLE.parent / 'example.json').read_text(
                encoding='utf-8'))['processing']
        settings = Settings(
            balsa=BalsaSettings(**processing['balsa']),
            gcode=GCodeSettings(emit=True, origin_side=1),
            dat_master=DatMasterSettings(**processing['design']),
            nesting=NestingSettings(**processing['nesting']))
        save_settings(preferences, settings)
        app = WingDXF(settings_file=preferences)
        app.withdraw()
        try:
            if app.settings != settings:
                raise RuntimeError('Shared settings were not restored')
            existing = root / APP_NAME
            existing.mkdir()
            previous = existing / '既存.dxf'
            previous.write_bytes(b'keep')

            sources = root / '翼データ'
            sources.mkdir()
            csv_path = sources / SAMPLE.name
            csv_path.write_bytes(SAMPLE.read_bytes())
            legacy = json.loads(SAMPLE.with_suffix('.json').read_bytes())
            legacy['spar_hole_index'] = 0  # The same spar hole as in the CSV.
            (sources / '旧形式.json').write_text(json.dumps(legacy), encoding='utf-8')
            (sources / '不正な入力.json').write_text('{}', encoding='utf-8')

            app._set_inputs([sources, csv_path])
            app._start_export(root)
            deadline = time.monotonic() + 45
            while app.running and time.monotonic() < deadline:
                app.update()
                time.sleep(0.02)
            result = app.result
            if result is None or result.folder is None:
                raise RuntimeError(result.errors if result else 'Generation did not finish')
            if result.folder == existing or previous.read_bytes() != b'keep':
                raise RuntimeError('Existing output was changed')
            # The same rib 13 arrives as CSV and JSON, so nesting
            # for the sample wing is held as a duplicate: one
            # invalid-input error plus one nesting-hold error.
            if (result.wings, result.files, len(result.errors), result.preparation_files) != (2, 6, 2, 2):
                raise RuntimeError(result)
            if not any(error.get('stage') == '板取り保留'
                       for error in result.errors):
                raise RuntimeError(result)
            manifest = json.loads((result.folder / 'manifest.json').read_bytes())
            hashes = _self_test_manifest_hashes(
                manifest, result.folder, [sources, csv_path])

            examples = SAMPLE.parent
            dat_sources = root / 'dat入力'
            dat_sources.mkdir()
            for example in ('ribs_from_dat.csv', 'naca3418.dat'):
                (dat_sources / example).write_bytes((examples / example).read_bytes())
            dat_folder, dat_wings, dat_errors = export_wings(
                [dat_sources], root / 'dat出力',
                balsa_settings=settings.balsa, gcode_settings=settings.gcode,
                dat_settings=settings.dat_master)
            if dat_folder is None or len(dat_wings) != 1 or dat_errors:
                raise RuntimeError(dat_errors or 'dat入力から生成できませんでした。')
            generated = dat_folder / '生成マスター' / 'デモ番翼-7リブ.json'
            if len(sorted(dat_folder.rglob('*.dxf'))) != 4 or not generated.is_file():
                raise RuntimeError('dat入力の出力が不足しています。')
            again, again_wings, again_errors = export_wings(
                [generated], root / 'dat再入力',
                balsa_settings=settings.balsa, gcode_settings=settings.gcode)
            if again is None or len(again_wings) != 1 or again_errors:
                raise RuntimeError(again_errors or '生成マスターを再入力できませんでした。')
            return dict(ok=True, wings=result.wings, dxf_files=result.files, errors=len(result.errors),
                        error_stages=sorted(error.get('stage') or '入力'
                                            for error in result.errors),
                        gcode_preparations=result.preparation_files, sha256=hashes,
                        dat_wings=len(dat_wings))
        finally:
            app.destroy()


def main():
    if len(sys.argv) == 3 and sys.argv[1] == '--self-test':
        receipt = Path(sys.argv[2])
        try:
            result = _self_test()
        except Exception as error:
            result = dict(ok=False, error=f'{type(error).__name__}  {error}')
        receipt.write_text(json.dumps(result, ensure_ascii=False) + '\n', encoding='utf-8')
        return int(not result['ok'])
    WingDXF().mainloop()
    return 0


if __name__ == '__main__':
    sys.exit(main())
