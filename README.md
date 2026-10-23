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
| 起動しないとき | `start.bat`（診断起動。環境・設定・Access 接続を確認し、ログをその場で表示） |

Python の場所を固定したい場合は `config\launcher.ini.sample` を `launcher.ini` にコピーして編集します。

## 画面

| 画面 | VBA | 内容 |
|---|---|---|
| 包装仕様表示 `/` | UserForm coilmaster | 納入先一覧（納入先・用途・№で検索）・よく使う包装仕様書№・選択中の要約・詳細（指導書／外装／内装／管理情報）。［コピーして閲覧を開く］で№をコピーし閲覧 URL を開く。［最新に更新］ |
| マスタ整備 `/maintenance` | DeleteRowsWithMultipleConditions / SuperCleanColumn93、定数 PATH_AIM_参照・DB_FILE | 包装仕様表示が読む Access の場所、よく使う包装仕様書№の一覧の編集。CSV を取り込み、条件削除・重複削除・93 列目の日付表記整形を実行。結果は PC のフォルダーへ保存（ダウンロードは使わない） |
| 状態 `/system` | （新規・基盤） | 起動情報、接続中のブラウザー、自動終了の抑制状況、ログの場所 |

## 構成

```
Start.vbs            通常起動（コンソール非表示）  ※Shift_JIS
start.bat / stop.bat 診断起動 / 停止               ※Shift_JIS
start_app.py         Python 側の起動開始点（環境確認・pycache をローカルへ）
launch_guard.py      多重起動防止・既存インスタンス確認・起動完了確認
server.py            Web サーバーだけを起動
process_manager.py   安全な停止（本アプリの PID を確認してから）
loading.html         起動待機画面
app_core/            共通基盤（設定・ログ・HTTP・接続監視・Windows API）
app/                 業務機能
  routes/            画面と API
  services/          業務ロジック（coilmaster_service / sheet_cleaning_service / vba_compat）
  repositories/      Access 読込（cscript+VBScript）・CSV
  models/ templates/ static/
assets/vbs/          Access 読込用 VBScript（Shift_JIS）
config/              設定（VBA の定数はここへ移動）
data/sample/         開発・テスト用サンプル（実データではない）
docs/                移植対応表・改善点と確認事項・検証手順・運用手順・元の VBA
tests/               自動テスト（unittest）
tools/               VBA 照合ツール・VBA 基準データ出力モジュール
```

実行時のファイル（ログ・プロセス情報・作業ファイル）は `%LOCALAPPDATA%\CoilPackagingSpec\` に置き、共有フォルダーへは書き込みません。

## Access の読み方（追加ライブラリなし）

```
Python ─ subprocess ─ cscript.exe ─ VBScript ─ ADODB.Connection ─ ACE OLE DB ─ 梱包資材マスタ.accdb
```

VBScript は VBA の `LoadFromAccdb` と同じ接続文字列・SQL（`SELECT * FROM [コイル包装仕様マスタ]`）・カーソルで読み、
値を `CStr` した文字列で UTF-16 ファイルへ書き出します。32/64bit の ACE 不一致時は SysWOW64 の cscript で自動再試行します。

## 設定（config/）

| ファイル | 内容 |
|---|---|
| `app_config.json` | アプリ ID・名称・ポート・ログ・接続監視（心拍・自動終了・スリープ復帰猶予） |
| `coilmaster.json` | VBA の定数（DB の場所・テーブル名・包装仕様書閲覧 URL・指定包装仕様書№ `FILTER_NOS`）。値は VBA と同一 |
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
- [docs/vba_source/](docs/vba_source/) — 移植元 VBA（UTF-8 に変換したもの）
