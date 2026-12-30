# 翼DXF (Wing DXF)

チーム別の設定は [ルールJSONの作り方](TEAM_RULES.md) を参照してください。

文字線データは同梱していません。刻印が必要な場合は「設定…」で所有チームIDを入力し、「翼の二次構造」でそのチームのローカル文字カタログを登録してください。他チームの生成へは引き継がれません。文字の有無により穴配置が変わる場合があるため、加工前に出力をご確認ください。

まず試す場合は `wing_dxf/examples/example.json` を選ぶこと。合成例リブと処理設定を1ファイルにまとめた変換要求JSONであり、これ1ファイルで補強用バルサ・三角バルサ・CNCリブと板取りDXFが生成される。

人力飛行機などの翼リブについて、翼型・リブ形状の入力データから
補強用バルサ・三角バルサ・CNCリブの2D DXFをローカルで生成する
ツールである。CADソフトを介さず、CSV／JSON／DAT入力から直接DXFを
書き出し、読み戻して単位と輪郭を確認する。板取りDXF、生成マスター
DXF、G-code加工準備の確認資料も出力できる。

## 処理設定と例示データについて

処理設定は必須入力であり、デフォルト値はない。補強用・三角バルサの
寸法、マスター生成条件、板取り条件は、処理設定JSON（統合形または
処理別3種）、変換要求JSON内の `processing`、設定画面で入力して保存した
`settings.json` のいずれかで全項目を指定する。不足項目がある場合は
不足項目を明示してエラーとし、生成しない。形状入力側の必須項目
（翼弦長等）が未指定の場合も同様にエラーとする。

同梱の例示データは、すべて実在の機体とは無関係な架空の値である。
`example.json` は処理設定を全項目含むため単体で生成できる。GUIでは「処理設定JSONを登録…」で処理設定JSONを一度登録してデフォルトに設定でき、次回以降の起動・生成でも毎回使われる。入力に処理設定JSONが含まれる場合はそちらを優先する。「登録解除」で解除でき、別のJSONを登録すれば変更できる。組み込みデフォルト値はない。登録したJSONがチーム用ルールの場合は、所属（`TeamID`／`identity.team`／入力一覧JSON）が一致する入力だけが生成され、PCに残る他チームの設定・文字カタログは使われない。
例示リブはNACA 3418翼型・翼弦長540 mmの合成マスターであり、
実在の機体の寸法ではない。実際の寸法は各自の設定で指定すること。

実機の寸法はリポジトリへ入れず、各自の `processing.local.json`
（`.gitignore` 対象）に処理設定JSONとして書いて、形状入力と一緒に
GUI／CLIで選択する。実形状のCSV／DAT／JSON、処理設定、生成物も
リポジトリ直下の `local/`（`.gitignore` 対象）へ置く。生成DXFと
`manifest.json` は置き場所によらず `.gitignore` 対象である。書式の雛形は
[wing_dxf/README.md](wing_dxf/README.md) の
「実寸法の設定ファイル（processing.local.json）」に示した。
GUIの設定画面で保存した `settings.json` も同様に各自の環境に置く。

## 使い方

デスクトップ版はこのリポジトリのReleasesから取得する
（Mac Apple Silicon / Windows x64）。

ソースから使う場合はPython 3.9以降で、リポジトリのルートから実行する。

```sh
# GUI
python3 -m wing_dxf.gui

# CLI（合成サンプル。example.jsonは処理設定を全項目含む）
python3 -S -m wing_dxf wing_dxf/examples/example.json \
    --output wing_dxf/results/example

# 実寸法の処理設定を一緒に指定する例
python3 -S -m wing_dxf local/<形状入力> local/processing.local.json \
    --output <出力先>
```

入力形式（形状マスターCSV／JSON、パラメータCSV＋DAT、一括CSV、
別チーム仮書式CSV、変換要求JSON、処理設定JSON）の詳細は
[wing_dxf/INPUT_SPEC.md](wing_dxf/INPUT_SPEC.md)、設定項目と出力の
詳細は [wing_dxf/README.md](wing_dxf/README.md) を参照すること。

## 開発

```sh
# 試験
python3 -m unittest discover -s tests -p 'test_wing_dxf*.py'

# 配布アプリのビルド（対象OS上、Tkinter付きPython 3.13）
python -m pip install -r wing_dxf/requirements-build.txt
python -m wing_dxf.build_app
python -m wing_dxf.build_app --verify
```

構成は次のとおりである。

| パス | 内容 |
| --- | --- |
| `wing_dxf/` | 本体パッケージ（GUI、CLI、共通計算、入力アダプター） |
| `wing_dxf/_geom/` | 幾何計算とDXF書き出しの取り込みモジュール |
| `wing_dxf/examples/` | 合成例示データ（NACA 3418、翼弦長540 mm） |
| `tests/` | 翼DXFの試験 |
| `.github/workflows/` | CI（試験）とmain更新・バージョンタグ起動のReleaseビルド |

設計原則は入力分離である。入力形式を読む部分（入力アダプター）と
翼の計算・DXF変換（共通処理）を分離し、形状データ入力と処理設定を
別入力として扱う。

## Releaseの命名

Release名は `0.6.1`、Gitタグは `v0.6.1` の形式です。
main更新時は最新の数値タグのパッチ番号を1つ進めます。
ソースの `VERSION` がそれより大きい場合はその番号を採用します。
明示的に `v1.0.0` などのタグをpushした場合はその番号を使います。
配布アプリにも同じ番号を設定します。
