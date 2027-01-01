# コイル包装仕様表示

Excel VBA の UserForm「coilmaster（コイル包装仕様マスタ）」と、同じブックの整備マクロを
Windows の EXE 1 つ（Rust）へ移したものです。ラインPC に Python も追加の部品も要りません。
EXE を直接開くと窓、`Start.vbs` からはブラウザ版で動きます（中身は同じです）。

- **VBA の良い点は残し、不具合・使いにくい点は改善**しています（いいとこどり）。並び順・右の一覧・詳細項目・削除条件・日付整形は VBA と同じ、
  検索後の行ずれ・重複削除の列ずれ・カタカナの半角化・分かりにくいエラー表示などは改善しました。一覧は [docs/改善点と確認事項.md](docs/改善点と確認事項.md)。
- VBA と同じ結果かどうかは、**実機の VBA を動かした結果と照合する仕組み**（[docs/検証手順.md](docs/検証手順.md)）で確認できます。

## 使い方（利用者）

| 操作 | 方法 |
|---|---|
| 起動（ブラウザ版） | `Start.vbs` をダブルクリック |
| 起動（窓） | `コイル包装仕様表示.exe` をダブルクリック |
| 使用 | 「包装仕様表示」画面（VBA のフォームと同じ配置） |
| 終了 | 右上の［終了］。窓は × でも終わります。ブラウザ版は画面を閉じるだけでも（すべての画面を閉じて 30 分たつと自動停止）。外からは `stop.bat` |
| 起動しないとき | `start.bat`（診断起動。環境・設定・DB の読込と整合性を確認し、ログをその場で表示） |

窓の版とブラウザ版は同時には動きません（同じデータの持ち主を 1 つにするため）。

## 画面

| 画面 | VBA | 内容 |
|---|---|---|
| 包装仕様表示 `/` | UserForm coilmaster | 納入先一覧（納入先・用途・№で検索）・よく使う包装仕様書№・選択中の要約・詳細（指導書／外装／内装／管理情報）。［コピーして閲覧を開く］で№をコピーし閲覧 URL を開く。［最新に更新］ |
| マスタ整備 `/maintenance` | DeleteRowsWithMultipleConditions / SuperCleanColumn93、定数 PATH_AIM_参照・DB_FILE | 包装仕様表示が読む DB の場所、よく使う包装仕様書№の一覧の編集。CSV を取り込み、条件削除・重複削除・93 列目の日付表記整形を実行。結果は PC のフォルダーへ保存（ダウンロードは使わない） |
| 状態 `/system` | （新規・基盤） | 起動情報、接続中のブラウザー、自動終了の抑制状況、ログ（書き先・一覧・表示・検索。前の場所のログも読める） |

## 構成

```
コイル包装仕様表示.exe  本体（画面・VBScript も中に入っている）
Start.vbs / start.bat  ブラウザ版の起動 / 診断起動     ※Shift_JIS
stop.bat               停止                           ※Shift_JIS
launcher_check.bat / launcher_stop.bat  ランチャー用（連携契約 v1）
config/                設定（VBA の定数はここへ移動）
----- ここから下は作るときだけ使う -----
core/                  業務の処理（画面と API・一覧・整備・SQLite / Access の読込・ログ・起動と停止）
core/tests/golden/     前の版（Python）の答え。いまの版と 1 文字ずつ比べる
src-tauri/             EXE（窓・--browser・引数）
web/                   HTML・CSS・JavaScript（EXE に組み込む）
contract/ e2e/         契約の確認 / 画面の操作・引き継ぎ・Python 無し起動の試験
tools/vba/             VBA 側の基準データを書き出すモジュール
docs/                  文書・元の VBA
```

実行時のファイル（プロセス情報・作業ファイル）は `%LOCALAPPDATA%\CoilPackagingSpec\` に置きます。
ログは日報複合ツールと同じ決まりで `<ログの出力パス>\coilspec\coilspec_[種類_]<PC名>_<日付>.log / .jsonl` に書きます
（出力パスが未設定・届かないときはこの端末の `logs\coilspec\` に同じ名前で。詳しくは [docs/運用手順.md](docs/運用手順.md) の 3）。

## データの読み方

既定は SQLite です（`config\coilmaster.json` の `data_source`）。

```
EXE（SQLite 組み込み）─ 梱包資材マスタ.sqlite3   ← 読み取り専用・読むたびに接続して閉じる
```

- 読み取り専用で開き、ファイルを作ったり変えたりしません。接続・ロックは読込の約 10 ms だけ
- 他の PC が書き込み中（database is locked）なら待ってやり直し、最後まで駄目なら案内を表示
- 他の PC での更新・日付の変化・設定の変更を検知して、古いデータを使い続けない
- 共有フォルダー上の SQLite の注意点と、確認事項への回答は [docs/SQLite運用.md](docs/SQLite運用.md)

`data_source: "access"` にすると従来どおり Access を読みます:

```
EXE ─ cscript.exe ─ VBScript ─ ADODB.Connection ─ ACE OLE DB ─ 梱包資材マスタ.accdb
```

## 設定（config/）

| ファイル | 内容 |
|---|---|
| `app_config.json` | アプリ ID・名称・接続監視（心拍・自動終了・スリープ復帰猶予）、ログ（`logging`: `tool_id`・`output_dir`＝ログの出力パス・`retention_days`） |
| `coilmaster.json` | VBA の定数（DB の場所・テーブル名・包装仕様書閲覧 URL・指定包装仕様書№ `FILTER_NOS`）、読込元（`data_source`）、SQLite の待ち時間・やり直し回数、データの新しさの確認間隔 |
| `vba_compat.json` | VBA 互換の細部（InStr の一致方式・StrConv の変換経路・Trim の対象文字）。照合ツールの推奨値で調整 |
| `maintenance.json` | マスタ整備の保存先・プレビュー行数など |

## 作り方と試験

```
cd core && cargo test                 業務の処理（前の版の答えとの突き合わせ）
cd src-tauri && cargo build --release  EXE（target/release/CoilPackagingSpec.exe）
node e2e/screen.js <exe> browser       画面の操作
node e2e/life.js <exe>                 本物のブラウザでの休止・閉じたあとの終了・起動直後の停止
```

Windows での確認は Actions の `desktop-windows` を手で流します（窓の操作・連携契約・前の版からの引き継ぎ・Python の無い状態での起動）。
成果物 `CoilPackagingSpec-windows` の EXE を `コイル包装仕様表示.exe` の名前にして、`Start.vbs`・`config\` と同じフォルダーに置きます。

## ドキュメント

- [docs/Rust移行台帳.md](docs/Rust移行台帳.md) — Python から Rust へ移した記録・違い・実機待ち
- [docs/連携契約_v1.md](docs/連携契約_v1.md) — ランチャーとの約束
- [docs/移植対応表.md](docs/移植対応表.md) — VBA の各処理といまの版の対応
- [docs/改善点と確認事項.md](docs/改善点と確認事項.md) — VBA から改善した点と、残る確認事項
- [docs/検証手順.md](docs/検証手順.md) — VBA の実行結果との照合方法・テスト一覧
- [docs/運用手順.md](docs/運用手順.md) — 起動・停止・ログ・接続監視・障害対応
- [docs/SQLite運用.md](docs/SQLite運用.md) — SQLite への切り替え・共有フォルダーでの注意・確認事項への回答
- [docs/vba_source/](docs/vba_source/) — 移植元 VBA（UTF-8 に変換したもの）
