"""Command line interface for local wing DXF generation."""

import argparse
import json
from pathlib import Path
import sys
import time

from ._publish import ArchiveError

from . import VERSION
from .export import export_wings
from .settings import load_settings


def _team_catalog(value):
    team, separator, path = value.partition('=')
    if not separator or not team.strip() or not path.strip():
        raise argparse.ArgumentTypeError(
            'チームID=カタログパス の形式で指定してください。')
    return team.strip(), path.strip()


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='翼データのCSV／JSONから補強用・三角バルサとCNCリブのDXFを生成します。'
                    'チーム用ルール使用時は、TeamID／identity.team の明示、'
                    'または入力一覧JSON（wing-dxf-input-assignments）による'
                    '所属指定が必要です。PC設定・文字カタログは所有チームが'
                    '一致する場合だけ使われます。')
    parser.add_argument('inputs', metavar='マスター', nargs='+', type=Path,
                        help='CSV／JSON／datファイル、処理設定JSON（統合／リブ生成／三角バルサ生成／補強用バルサ生成）、'
                             '入力一覧JSON、またはそれらが入ったフォルダ')
    parser.add_argument('-o', '--output', required=True, type=Path, help='出力するフォルダ')
    parser.add_argument('--settings', type=Path,
                        help='翼DXFの共通設定ファイル（所有チームIDとチーム別文字カタログ登録を含む）')
    parser.add_argument('--team-catalog', action='append', default=[],
                        type=_team_catalog, metavar='チームID=パス',
                        help='このチーム専用のローカル文字カタログを明示登録する（複数可）')
    parser.add_argument('--local-diagnostics', type=Path,
                        help='詳細診断（入力パス・生メッセージ含む）の保存先。'
                             '出力フォルダの外に明示指定した場合だけ書く')
    parser.add_argument('--version', action='version', version=VERSION)
    args = parser.parse_args(argv)
    if args.local_diagnostics is not None:
        # Detailed diagnostics carry absolute paths and raw
        # messages: they must never land in the shared output
        # folder (itself, below it, or through a link), nor
        # overwrite a shared artifact such as manifest.json.
        output = args.output.expanduser().resolve()
        diagnostics_path = args.local_diagnostics.expanduser().resolve()
        if (diagnostics_path == output
                or output in diagnostics_path.parents
                or diagnostics_path.name == 'manifest.json'):
            print('詳細診断の保存先は出力フォルダの外に'
                  '指定してください。', file=sys.stderr)
            return 1
    started = time.perf_counter()
    diagnostics = []
    try:
        options = {}
        if args.settings is not None:
            settings = load_settings(args.settings, missing_ok=False)
            options.update(balsa_settings=settings.balsa, gcode_settings=settings.gcode,
                           dat_settings=settings.dat_master,
                           nesting_settings=settings.nesting,
                           label_catalogs=dict(settings.label_catalogs),
                           settings_team=settings.team_id)
        if args.team_catalog:
            catalogs = dict(options.get('label_catalogs') or {})
            catalogs.update(dict(args.team_catalog))
            options['label_catalogs'] = catalogs
        destination, wings, errors = export_wings(
            args.inputs, args.output.expanduser().absolute(),
            diagnostics_out=diagnostics, **options)
        if args.local_diagnostics is not None:
            payload = diagnostics[0] if diagnostics else {
                'errors': errors, 'notices': []}
            args.local_diagnostics.expanduser().write_text(
                json.dumps(payload, ensure_ascii=False, indent=2,
                           default=str) + '\n', encoding='utf-8')
    except (ArchiveError, OSError, ValueError) as error:
        print(f'保存できませんでした。{error}', file=sys.stderr)
        return 1
    for notice in (diagnostics[0]['notices'] if diagnostics else []):
        print(notice, file=sys.stderr)
    for error in errors:
        print('　'.join(str(error[key]) for key in ('input', 'rib', 'stage', 'message') if key in error),
              file=sys.stderr)
    if destination is None:
        print('保存できる翼データがありません。', file=sys.stderr)
        return 1
    print(f'{len(wings)}リブ・{sum(len(wing["outputs"]) for wing in wings)} DXFを保存しました。')
    print(destination)
    print(f'処理時間 {time.perf_counter() - started:.3f} 秒')
    return int(bool(errors))


if __name__ == '__main__':
    sys.exit(main())
