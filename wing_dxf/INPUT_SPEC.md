# 翼DXF 入力仕様と拡張手順

翼DXFは、入力形式を読む部分（入力アダプター）と、翼の計算・DXF変換（共通処理）を分離する。設計原則は次の2点である。

1. **入力形式を増やす**：別チームの入力は、入力側の設定またはアダプターの追加だけで処理できる。日本語の「番翼-番号」へ名称を書き換える作業は不要である。
2. **入力手段を外す**：GUIなし、入力ファイルなし、ユーザー設定や同梱サンプルの読み込みなしで、メモリ上の設計データから同じ部品形状とDXFバイト列を生成できる。

本アプリはDXF Modifierであり、形状データ入力（DAT／CSV／JSON等）と処理設定（二次構造・板取り・穴・文字等の処理条件）は別入力である。処理設定は独立したJSON入力として指定でき、形状データを変えずに処理設定だけを差し替えて適用できる。変換要求JSONでも形状（`ribs`）と処理設定（`processing`）は分離したオブジェクトであり、同じ分離を保つ。

共通処理は [core.py](core.py) の `convert_ribs` / `convert_rib` / `plan_nesting` である。メモリ上の値（識別、入力のまとまり、形状または翼型点列と解決済み設計条件、検証済み文字線、実行条件）だけを受け取り、GUI、CLI、CSV・JSONのキー、ファイル名の解析、ホームディレクトリ、暗黙の設定読み込みには依存しない。入力アダプターは [adapters.py](adapters.py) と既存の形式別リーダーであり、ファイル列挙、拡張子・見出し・文字コードの判別、列名の対応、相対パス解決、単位解釈、チーム規則を入口で解決する。「名前から番号を抽出する」旧来の規則は互換アダプター（`adapters.legacy_identity` と既存リーダー）に閉じ込めてあり、共通計算の前提ではない。

## 共通データ

| 区分 | 内容 |
| --- | --- |
| 識別 `Identity` | チーム、翼ID、リブID、表示名、文字線キー、出力名。同名の左右翼や別チームを混ぜない。表示名は表示専用であり、識別や文字の決定に使わない |
| 入力のまとまり `SourceRef` | 元入力ID、対象行、パイプ穴Y統一の範囲、板取りの対象範囲。ファイルパスの解釈は入力側で完了する |
| 形状 | XY平面、cm単位、許容差、順序付き輪郭、元線IDと部分区間、アンカー、補助線、リブ実外周、元穴、文字線。確定形状JSON（`schema_version: 1`、`units: "cm"`）または元スケッチ記録（`sketch`）で渡す |
| 生成条件 | 翼型点列（DAT読込はアダプター、点列からのマスター生成は共通処理）と解決済み設計値。作図計画と座標変換済みマスターの両方を保持する |
| 実行条件 | 二次構造、板取り等の確定値。画面状態、設定パス、未読の参照ファイルは持ち込まない |

座標系は次のとおりである。マスター形状はcm、同一XY平面、輪郭区間は端点連続の閉ループ。dat生成マスターは前縁原点・翼弦+X軸の正規座標系であり、迎角は `source.angle_of_attack_deg` に記録する。マスターDXFは作図計画の座標系（桁穴中心原点、迎角回転あり）、部品DXFはmmである。単位は各値で明示し、曖昧な形式や単位は推測せず、入力名・行・列と必要な修正を診断で返す。

## 現行入力経路

| 経路 | 必須項目 | 単位・欠損値・優先順位 |
| --- | --- | --- |
| 形状マスターCSV | `rib`、`element`、座標列 | 座標・半径は `_cm` 列でcm、`_mm` 列でmm（5列まとめて切替）。UTF-8、BOM可 |
| 確定形状JSON | `schema_version`、`units`、`name`、`tolerance_cm`、`inner_outline`、`guides`、`original_holes` | cm固定。生成マスターJSONも再入力可能 |
| 元スケッチ記録JSON | 共通項目＋`sketch.lines`、`profiles`、`angle_tolerance` | 確定輪郭との混在、一意に決まらない形状は拒否 |
| パラメータCSV＋DAT | `rib,dat,chord_mm` | DATはCSVからの相対パス。行の上書きは4項目のみ、他はマスター生成設定 |
| 一括CSV＋DAT | 個別設定表と共通設定 | UTF-8・CP932。表セル＞共通設定＞処理設定JSON・設定画面。空セルは下位へフォールバックし、どこにもない項目は不足として報告してエラーとする。パイプ穴Y統一は同一CSV・同一翼内のみ |
| DAT単体 | 翼型座標ファイル | 翼弦長・翼番号・マスター番号はマスター生成設定から取得。番号未設定は失敗 |
| 別チーム仮書式CSV（下記） | `WingID,Station,DisplayName,MarkKey,AirfoilFile,Chord_mm,SparDiameter_mm`（＋`TeamID`） | 単位は列名の `_mm` が示す。欠損列・欠損値は行単位の診断。チーム用ルール使用時は `TeamID` 必須（空欄・不一致は拒否） |
| 入力一覧JSON | `kind: "wing-dxf-input-assignments"`、`team`、`files[].path`（相対パス）、`files[].sha256` | IDを持てない入力（DAT単体・旧形式・参照DAT）の所属を明示するローカル文書。内容変更で無効化 |
| 変換要求JSON（下記） | `kind`、`schema_version`、`ribs`（識別・形状） | 形状と `processing`（処理設定）を分離。単位は項目名と `units` で明示 |
| 処理設定JSON（下記） | `kind`、`schema_version`、`processing` | 形状を持たない別入力。形状入力と一緒に選択し、バッチ全体に適用 |
| リブ生成処理設定JSON（下記） | `kind`、`schema_version`、`processing` | リブ生成処理（`processing.design`）と共通項目のみ |
| 三角バルサ生成処理設定JSON（下記） | `kind`、`schema_version`、`processing` | 三角バルサ生成処理（`triangle_*`）と共通項目のみ |
| 補強用バルサ生成処理設定JSON（下記） | `kind`、`schema_version`、`processing` | 補強用バルサ生成処理（`stringer_offset_mm`）と共通項目のみ |

ファイル選択ではCSV・JSON・DATを個別指定できる。フォルダは直下のCSV・JSONが対象であり、参照用DATは独立したリブに数えない。同じファイルの重複は除去する。

形状ファイル以外の入力も用途で区別する。変換要求JSONは `kind: "wing-dxf-conversion-request"`、処理設定JSONは統合形 `kind: "wing-dxf-processing-settings"` と処理別3種（リブ生成 `wing-dxf-rib-processing-settings`、三角バルサ生成 `wing-dxf-triangle-balsa-processing-settings`、補強用バルサ生成 `wing-dxf-support-balsa-processing-settings`）で判別し、いずれも `schema_version: 1` のみ対応する。共通設定JSON（二次構造・マスター生成・板取り・G-code準備と画面のスケッチ状態）、文字線カタログ（`{"schema_version":1,"units":"cm","labels":{...}}`）、`manifest.json` は翼マスターではない。判定は次のとおりである。マスターJSONは `schema_version: 1`、`units: "cm"` と `inner_outline`/`guides` または `sketch` を持つ。カタログは `labels` を持ち輪郭を持たない。設定JSONは `secondary_structure` 等の節を持ち `schema_version` を持たない。manifestは `wings`、`counts` を持つ出力記録である。これらをマスターとして渡すと形状検証で失敗し、誤処理はしない。

## チーム用ルールと隔離

統合形の直下に `team` を指定すると、チーム別の完全な設定として扱います。[手順と追加項目](../TEAM_RULES.md) を参照してください。

チーム用ルール使用時は厳格な所属確認が既定である。CSVの `TeamID` とJSONの `identity.team` をルールへ照合し（大文字小文字を区別）、空欄・矛盾・複数ルールを拒否する。IDを持てない形式は入力一覧JSONで入力ごとに所属を明示する。寸法・二次構造・板取り・文字・加工準備の取得元はルールと同一チームのローカル登録だけであり、無所属のPC設定、別チームの値、変換要求の埋め込み `processing` をベースにマージしない。旧形式はルールなしの明示的な互換経路でのみ使い、混用やエラー時の自動切替はしない。文字カタログはこのPCでチームIDに紐付けて登録し（GUI設定画面、CLI `--team-catalog`）、同一チームの明示選択だけを許可する。JSON入力の `label_catalog_path` は `null` のみ受け付け、パス指定は `input_label_catalog_path_forbidden` で拒否する。登録なしは文字なし、登録ファイルの欠落・破損は `label_catalog_invalid` で停止する。ルールなしでも、明示 `TeamID`／`identity.team`／入力一覧の所属に対して、所有チームが一致しないPC設定（所有者不明を含む）は適用しない。文字カタログは所属と所有者を確定した後に、該当チームの登録だけを開く。独立した処理設定JSONまたは埋め込み `processing` が必須項目を全て含む自己完結型入力はPCの状態に依存しない。入力一覧のチームがルール・明示ID・参照DATの所属と矛盾する入力は変換前に `input_team_mismatch` で拒否する。CSVの所属確認と変換は形式別リーダーの同一解析結果（列・行・参照パス、元の行番号）を共用し、先頭の空行・空白行や一括CSVの共通設定ブロックで参照DATを見落とさない。解析失敗は「参照なし」と扱わず、所属を確認できない入力は変換前に診断して止める。入力一覧でハッシュ確認した内容そのものを変換に使う。

出力の `manifest.json`（`manifest_format: 2`）は共有用記録であり、許可項目（件数、相対出力名、出力ハッシュ、採用した処理結果、診断コード・入力番号・行番号、固定文）だけから新規構築する。元の設定オブジェクト、入力名・パス、拒否入力の名前・チームID、生の例外文、未使用のルール・G-code設定、文字カタログ参照は含まない。詳細診断はGUI・CLI画面と、明示指定時のローカル診断ファイル（CLI `--local-diagnostics`、出力先外）に限定する。旧形式の `settings` 節と `input`／`message` 生文は廃止し、読込側は `input_index`／`row`／`code` を使う。

## 別チーム仮書式の実証例

実在チームの書式ではない試験用の仮書式を [examples/team_b/ribs.csv](examples/team_b/ribs.csv) に同梱する。この列名を全チームに強制しない。

```csv
WingID,Station,DisplayName,MarkKey,AirfoilFile,Chord_mm,SparDiameter_mm,TeamID
PANEL-Q,ST-07,ORBIT-PANEL-Q-07,7,naca3418.dat,540,38,ORBIT
```

`PANEL-Q` が翼ID、`ST-07` がリブID、`ORBIT-PANEL-Q-07` は表示名、`7` は文字線キーである。表示名の数字からリブIDや文字は決めない。表示名を `Port Root` に変えても形状・穴・所属翼・文字は変わらず、`PANEL-Z` に同じリブIDがあっても板取りは分かれる。文字線キーが未知の場合は文字なしで出力し通知する（別の文字へ置換しない）。単位を示す列名が欠けている場合は必須列不足として診断する。

GUIでは「マスター入力」で `examples/team_b/ribs.csv` と `examples/team_b/processing.json` をファイル追加し、通常どおり一括生成する。CLIでは次のとおりである。

```sh
python3 -S -m wing_dxf wing_dxf/examples/team_b/ribs.csv wing_dxf/examples/team_b/processing.json --output wing_dxf/results/team_b
```

パラメータCSV経路の合成例と同じ翼型・実効寸法・文字線を指定しており、個別3種DXFのSHA-256が一致する。名前と出典が違うためmanifest全体の一致は求めない。

## 変換要求JSONと処理設定JSON

内部の変換要求（識別・入力のまとまり・形状・文字線・実行条件）をJSONで直接指定できる。形状データと処理設定の分離を保つため、変換要求JSONでは `ribs`（形状）と `processing`（処理設定）を別オブジェクトにし、処理設定だけを差し替えて同じ形状に適用できる。処理設定だけの独立入力もあり、形状入力（DAT／CSV／JSON）と一緒にGUI・CLIで選択するとバッチ全体に適用される。

```json
{
  "kind": "wing-dxf-conversion-request",
  "schema_version": 1,
  "processing": {
    "balsa": {"plate_thickness_mm": 4.5},
    "nesting": {"emit": true, "board_width_mm": 130,
                "board_length_mm": 760, "gap_mm": 7,
                "triangle_quantity": 3}
  },
  "ribs": [{
    "identity": {"team": "ORBIT", "wing_id": "PANEL-Q",
                 "rib_id": "ST-07",
                 "display_name": "ORBIT-PANEL-Q-07", "mark_key": "7"},
    "source": {"input_id": "request.json", "row": 1,
               "nesting_scope": "ORBIT/PANEL-Q"},
    "kind": "airfoil",
    "airfoil": {"name": "NACA 3418", "units": "chord",
                "points": [[1.0, 0.0], [0.999623, 0.000122]]},
    "chord_mm": 540,
    "design": {"spar_diameter_mm": 38},
    "label": {"key": "7"}
  }]
}
```

同梱例は [examples/team_b/conversion_request.json](examples/team_b/conversion_request.json) であり、別チーム例の個別3種DXFが合成例とSHA-256一致する。処理設定だけの例は [examples/team_b/processing.json](examples/team_b/processing.json) である。

処理設定は、生成処理ごとに分離した3つのJSONとしても入力できる。リブ生成処理設定JSON（`kind: "wing-dxf-rib-processing-settings"`、例 [examples/team_b/rib_processing.json](examples/team_b/rib_processing.json)）は `processing.design` を受け付ける。三角バルサ生成処理設定JSON（`kind: "wing-dxf-triangle-balsa-processing-settings"`、例 [examples/team_b/triangle_balsa_processing.json](examples/team_b/triangle_balsa_processing.json)）は `processing.balsa` のうち `triangle_offset_mm`、`triangle_rectangle_width_mm`、`triangle_rectangle_depth_mm`、`triangle_upper_distance_mm`、`triangle_lower_distance_mm`、`triangle_upper_hole_shift_mm` を受け付ける。補強用バルサ生成処理設定JSON（`kind: "wing-dxf-support-balsa-processing-settings"`、例 [examples/team_b/support_balsa_processing.json](examples/team_b/support_balsa_processing.json)）は `processing.balsa` のうち `stringer_offset_mm` を受け付ける。共通項目 `hole_diameter_mm`、`plate_thickness_mm`、`hole_color_aci`、`label_color_aci`（いずれも `processing.balsa` 内。色はAutoCAD Color Indexの整数1～255、必須項目）と `processing.nesting` は3種類すべてで受け付ける。`label_catalog_path` は `null` のみ受け付け、ローカルパス指定は拒否する（カタログはチーム登録のみ）。他の処理に属する項目（例：三角バルサ用に `stringer_offset_mm`、補強用に `triangle_*`、リブ用に二次構造の処理別項目、バルサ用に `design`）は未知項目として診断し、推測で適用しない。統合形の処理設定JSONと変換要求JSONは従来どおり使える。

| 項目 | 必須 | 内容・単位・欠損値 |
| --- | --- | --- |
| `kind` / `schema_version` | 必須 | 変換要求は `wing-dxf-conversion-request`、処理設定は統合形 `wing-dxf-processing-settings` または処理別3種（`wing-dxf-rib-processing-settings`、`wing-dxf-triangle-balsa-processing-settings`、`wing-dxf-support-balsa-processing-settings`）。版は1のみ対応し、未知の版は診断で返す |
| `processing.balsa` | 任意 | 二次構造の部分指定。項目名はmm単位を含む（例 `plate_thickness_mm`）。省略項目は下位の優先順位で補い、どこにも指定がなければ不足項目としてエラーとする |
| `processing.nesting` | 任意 | 板取り設定。`null` はその翼（独立入力では全体）の板取りなしを明示する |
| `processing.design` | 任意 | マスター生成条件（桁穴・パイプ穴・ストリンガー等、mm／%／degは項目名が示す）。省略項目は下位の優先順位で補い、どこにも指定がなければ不足項目としてエラーとする |
| `ribs[].identity` | 必須 | `team`、`wing_id`、`rib_id`、`display_name` は必須。`mark_key`、`output_name` は任意。表示名から識別を推定しない |
| `ribs[].source` | 任意 | `input_id`、`row`、`unify_scope`（パイプ穴Y統一範囲）、`nesting_scope`（板取り範囲）。省略時は入力ファイル名・配列順・`team/wing_id` |
| `ribs[].kind` | 必須 | `airfoil`（翼型点列＋設計条件）または `master`（確定形状／元スケッチ記録の埋め込み） |
| `ribs[].airfoil` | airfoil時必須 | `units: "chord"`（翼弦長で正規化）を明示し、`points` は `[x, y]` または `[x, y, z]` の順序付き点列。`chord_mm` は正のmm値 |
| `ribs[].design` | 任意 | そのリブの設計条件の部分指定。`processing.design` より優先する |
| `ribs[].master` | master時必須 | 確定形状JSON（`schema_version: 1`、`units: "cm"`）または元スケッチ記録をそのまま埋め込む |
| `ribs[].label` | 任意 | `{"key": "7"}`（カタログ参照）、`{"strokes_cm": [[[x,y,0],[x,y,0]]]}`（線データ埋め込み、cm）、`{"none": true}`（文字なし）のいずれか1つ。省略時は `identity.mark_key` をキーとして使う。未知のキーは文字なし＋通知であり、別の文字へ置換しない |
| `ribs[].rib_number` / `stringer_surfaces` | 任意 | リブ番号（1以上の整数）、ストリンガー配置面（`upper`／`lower`／`both` の配列） |

未知の項目、欠損、不正値は推測せずコード付き診断で返す（下表）。リブ単位の失敗はそのリブだけを除き、他のリブは出力する。メモリ上の変換要求は `adapters.dump_conversion_request` でこの書式へ書き出せ、読み戻して同じDXFバイト列になる。

処理設定の優先順位は次のとおりである（上ほど優先）。

1. 変換要求JSONのリブ個別指定（`design`、`label`）
2. 独立入力の処理設定JSON群（統合形・処理別3種、バッチ全体）
3. 変換要求JSON内の `processing`（そのファイルのリブのみ）
4. GUI設定・CLIの `--settings`（設定画面で入力して保存した `settings.json`）

処理設定は必須入力であり、組み込みデフォルト値はない。GUIで処理設定JSONを登録してデフォルトに設定した場合は、入力に処理設定JSONが含まれない生成で登録済みJSONを毎回適用する。入力に処理設定JSONが含まれる場合はそちらを優先する。登録はユーザーの明示操作であり、解除・変更できる。上記いずれの経路でも
指定されなかった必須項目がある場合は、不足項目を明示してエラーとし、
生成しない。形状入力側の必須項目（翼弦長等）も同様である。
`examples/example.json` は処理設定を全項目含むため単体で生成できる。

独立入力の処理設定JSONは、統合形と処理別3種を複数同時に指定できる。指定されたファイルは項目単位で統合する。複数のファイルが同じ項目（共通項目を含む）を異なる値で指定した場合は、その項目だけを曖昧として診断（`input_ambiguous_processing`）を返して適用せず、下位の優先順位で決める。他の項目は適用する。同じ値の指定は適用する。`processing.nesting` は全体を1項目として扱い、異なる値の同時指定では板取り設定を適用しない。適用した入力は種類ごとに通知と `manifest.json` の `processing_settings_inputs`（`kind` と入力番号の列）に記録し、`processing_settings_input` には1件なら入力番号、複数なら入力番号の列を記録する。同一翼内で板取り設定が一致しない場合は、その翼の板取りを保留する。


## 診断

失敗と通知はコードと対象範囲で管理し、日本語メッセージの部分一致には依存しない。GUI・CLIはローカル詳細（入力パス・生メッセージ）を表示し、manifestは共有用の固定文・入力番号・行番号だけを記録する。主なコードは次のとおりである。

| コード | 範囲 | 意味 |
| --- | --- | --- |
| `input_failed` | input | 入力ファイル単位の失敗 |
| `input_missing_columns` | input | 必須列（単位を含む）の欠損 |
| `input_row_invalid` | rib | 行単位の欠損・不正値 |
| `rib_conversion_failed` | rib | 形状計算の失敗 |
| `master_dxf_failed` | rib | マスターDXF生成の失敗 |
| `label_missing` | rib | 文字線不足のため文字なし出力（通知） |
| `nesting_held` / `nesting_held_duplicate` | wing | 板取り保留（重複・失敗リブ・識別不能入力） |
| `nesting_failed` | wing | 板取り配置の失敗 |
| `gcode_preparation_failed` | rib | G-code準備資料の失敗 |
| `input_schema_unsupported` | input | 変換要求／処理設定JSON（統合形・処理別3種）の `kind`・`schema_version` が未対応 |
| `input_missing_fields` | input / rib | 必須項目の欠損 |
| `input_invalid_value` | input / rib | 不正な値・単位の未明示 |
| `input_unknown_fields` | input / rib | 未知の項目 |
| `input_ambiguous_processing` | input | 複数の処理設定JSONが同じ項目を異なる値で指定（その項目は適用しない） |
| `input_team_mismatch` | rib | 入力のチームIDがルールと不一致（大文字小文字を区別） |
| `input_team_unassigned` | rib | チーム用ルール使用時に所属が未明示（TeamID空欄・入力一覧なし） |
| `input_assignment_stale` | input | 入力一覧の確認後に内容が変更された、または割当てが競合（明示TeamIDがあっても該当入力・依存入力を除外） |
| `input_assignment_incomplete` | input | 入力一覧で承認した入力の参照DATが同チームで未登録 |
| `input_processing_unreadable` | input | ルール／処理設定JSONが欠落・破損、または用途を判定できない破損JSON（空・1文字・途中切断、名前不問）。旧モードへ移行せず生成停止。形状だけの失敗と確定できる場合は部分成功を維持 |
| `input_processing_mixed` | rib | チーム用ルールと変換要求の埋め込み処理設定の併用 |
| `input_label_catalog_path_forbidden` | input | JSON入力からの文字カタログパス指定 |
| `label_catalog_invalid` | input | 同一チームに登録された文字カタログが欠落・破損 |

manifestの各エラーには `code`、`scope`、`input_index`、固定文の `message`（該当時は `row`）が入る。明示識別で処理したリブには `identity`（チーム、翼ID、リブID、表示名、文字線キー）が入る。

## 新形式の追加方法

1. `adapters.py` に判定関数（見出し等）と読み取り関数を追加し、ファイル・列名・単位・相対パス・チーム規則を解決して `core.RibRequest` の列と `core.Diagnostic` の列を返す。
2. `export.py` の `_read_masters` に判定の分岐を1つ追加し、リクエストをマスタータプルへ変換する（別チーム仮書式の `_read_team_masters` が例）。共通計算 `core.py`、部品計算、DXF生成は変更しない。
3. 識別は必ず明示する。表示名から番号や文字を推定しない。文字線は検証済みの線を渡し、不足時は文字なし＋通知とする。
4. 入力例を `examples/` に同梱し、既存形状との図形比較、表示名変更の不変性、左右翼の分離、欠損単位・文字線の扱いを試験する。

値の優先順位は形式ごとに明示し、採用した値と由来（入力ID、行、実効設定）を追跡できるようにする。一方のチームの設定を別チーム選択時に暗黙に混ぜない。
