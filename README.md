# 翼DXF ブラウザ版

GitHub Pages の gh-pages ブランチ直下から配信。ビルド済みの静的ファイルを使い、入力ごとに専用 Worker と一時ファイルシステムを作成し、処理後に破棄します。

- [翼DXF 0.6.2](https://github.com/tokutori/Wing_Data_Generator_As_DXF/tree/a3a626c) の公開ソースを使用。更新時は公開用のクリーンな checkout を指定して `python3 build.py ../pages-src` を実行し、バージョン表示と回帰試験も更新します。アプリのリリースとは独立しています。
- convert.py は単一ワーカー内でのみ保存先の重複確認と rename を行います。図面の生成は元の export_wings を使用します。
- [Pyodide 0.27.7](https://github.com/pyodide/pyodide/tree/0.27.7) (MPL-2.0) と [fflate 0.8.2](https://github.com/101arrowz/fflate/tree/v0.8.2) (MIT) の npm 配布物を runtime に同梱。Python のライセンスも同ディレクトリに収録。
- ローカル確認は `python3 -m http.server 8000 --bind 127.0.0.1` を使用します。
