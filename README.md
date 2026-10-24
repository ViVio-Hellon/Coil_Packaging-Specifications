# コイル包装仕様表示（Web 版）

Excel VBA の UserForm「coilmaster（コイル包装仕様マスタ）」と、同じブックの整備マクロを
Python（標準ライブラリのみ）の社内向け Web アプリへ移植したものです。
「汎用Webアプリ作成 基盤仕様書」の構成（起動入口・待機画面・多重起動防止・ログ・安全な停止・接続監視）に沿っています。

- **VBA の良い点は残し、不具合・使いにくい点は改善**しています（いいとこどり）。並び順・右の一覧・詳細項目・削除条件・日付整形は VBA と同じ、
  検索後の行ずれ・重複削除の列ずれ・カタカナの半角化・分かりにくいエラー表示などは改善しました。一覧は [docs/改善点と確認事項.md](docs/改善点と確認事項.md)。
- VBA と同じ結果かどうかは、**実機の VBA を動かした結果と照合する仕組み**（[docs/検証手順.md](docs/検証手順.md)）で確認できます。

## 使い方（利用者）

| 操作 | 方法 |
|---|---|
| 起動 | `Start.vbs` をダブルクリック（待機画面 → 準備ができると自動で画面が開きます） |
| 使用 | ブラウザーの「包装仕様表示」画面（VBA のフォームと同じ配置） |
| 終了 | ブラウザーを閉じる（すべての画面を閉じて 30 分たつと自動停止）／`stop.bat`／「状態」画面の停止ボタン |
| 起動しないとき | `start.bat`（診断起動。環境・設定・DB の読込と整合性を確認し、ログをその場で表示） |

Python の場所を固定したい場合は `config\launcher.ini.sample` を `launcher.ini` にコピーして編集します。

## 画面

| 画面 | VBA | 内容 |
|---|---|---|
| 包装仕様表示 `/` | UserForm coilmaster | 納入先一覧（納入先・用途・№で検索）・よく使う包装仕様書№・選択中の要約・詳細（指導書／外装／内装／管理情報）。［コピーして閲覧を開く］で№をコピーし閲覧 URL を開く。［最新に更新］ |
| マスタ整備 `/maintenance` | DeleteRowsWithMultipleConditions / SuperCleanColumn93、定数 PATH_AIM_参照・DB_FILE | 包装仕様表示が読む DB の場所、よく使う包装仕様書№の一覧の編集。CSV を取り込み、条件削除・重複削除・93 列目の日付表記整形を実行。結果は PC のフォルダーへ保存（ダウンロードは使わない） |
| 状態 `/system` | （新規・基盤） | 起動情報、接続中のブラウザー、自動終了の抑制状況、ログ（書き先・一覧・表示・検索。前の場所のログも読める） |

## 構成

```
Start.vbs            通常起動（コンソール非表示）  ※Shift_JIS
start.bat / stop.bat 診断起動 / 停止               ※Shift_JIS
start_app.py         Python 側の起動開始点（環境確認・pycache をローカルへ）
launch_guard.py      多重起動防止・既存インスタンス確認・起動完了確認
server.py            Web サーバーだけを起動
process_manager.py   安全な停止（本アプリの PID を確認してから）
loading.html         起動待機画面
app_core/            共通基盤（設定・ログ出力・HTTP・接続監視・Windows API）
app/                 業務機能
  routes/            画面と API
  services/          業務ロジック（coilmaster_service / sheet_cleaning_service / vba_compat）
  repositories/      SQLite 読込（標準 sqlite3）・Access 読込（cscript+VBScript）・設定保存
  models/ templates/ static/
assets/vbs/          Access 読込用 VBScript（Shift_JIS）
config/              設定（VBA の定数はここへ移動）
data/sample/         開発・テスト用サンプル（実データではない）
docs/                移植対応表・改善点と確認事項・検証手順・運用手順・元の VBA
tests/               自動テスト（unittest）
tools/               VBA 照合ツール・VBA 基準データ出力モジュール
```

実行時のファイル（プロセス情報・作業ファイル）は `%LOCALAPPDATA%\CoilPackagingSpec\` に置きます。
ログは日報複合ツールと同じ決まりで `<ログの出力パス>\coilspec\coilspec_[種類_]<PC名>_<日付>.log / .jsonl` に書きます
（出力パスが未設定・届かないときはこの端末の `logs\coilspec\` に同じ名前で。詳しくは [docs/運用手順.md](docs/運用手順.md) の 3）。

## データの読み方（追加ライブラリなし）

既定は SQLite です（`config\coilmaster.json` の `data_source`）。

```
Python ─ sqlite3（標準ライブラリ）─ 梱包資材マスタ.sqlite3   ← 読み取り専用・読むたびに接続して閉じる
```

- 読み取り専用で開き、ファイルを作ったり変えたりしません。接続・ロックは読込の約 10 ms だけ
- 他の PC が書き込み中（database is locked）なら待ってやり直し、最後まで駄目なら案内を表示
- 他の PC での更新・日付の変化・設定の変更を検知して、古いデータを使い続けない
- 共有フォルダー上の SQLite の注意点と、確認事項への回答は [docs/SQLite運用.md](docs/SQLite運用.md)

`data_source: "access"` にすると従来どおり Access を読みます:

```
Python ─ subprocess ─ cscript.exe ─ VBScript ─ ADODB.Connection ─ ACE OLE DB ─ 梱包資材マスタ.accdb
```

## 設定（config/）

| ファイル | 内容 |
|---|---|
| `app_config.json` | アプリ ID・名称・ポート・接続監視（心拍・自動終了・スリープ復帰猶予）、ログ（`logging`: `tool_id`・`output_dir`＝ログの出力パス・`retention_days`） |
| `coilmaster.json` | VBA の定数（DB の場所・テーブル名・包装仕様書閲覧 URL・指定包装仕様書№ `FILTER_NOS`）、読込元（`data_source`）、SQLite の待ち時間・やり直し回数、データの新しさの確認間隔 |
| `vba_compat.json` | VBA 互換の細部（InStr の一致方式・StrConv の変換経路・Trim の対象文字）。照合ツールの推奨値で調整 |
| `maintenance.json` | マスタ整備の保存先・プレビュー行数など |

## テスト

```
python -m unittest discover -s tests -t .
```

Windows（ラインPC）で Windows API を使った比較も確認する場合は `set TEST_ENGINE=windows` を付けて実行します。

## ドキュメント

- [docs/移植対応表.md](docs/移植対応表.md) — VBA の各処理と Web 版の対応
- [docs/改善点と確認事項.md](docs/改善点と確認事項.md) — VBA から改善した点と、残る確認事項
- [docs/検証手順.md](docs/検証手順.md) — VBA の実行結果との照合方法・テスト一覧
- [docs/運用手順.md](docs/運用手順.md) — 起動・停止・ログ・接続監視・障害対応
- [docs/SQLite運用.md](docs/SQLite運用.md) — SQLite への切り替え・共有フォルダーでの注意・確認事項への回答
- [docs/vba_source/](docs/vba_source/) — 移植元 VBA（UTF-8 に変換したもの）
