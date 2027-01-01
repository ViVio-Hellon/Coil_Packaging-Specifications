# Rust 移行台帳

Python（標準ライブラリの Web）で動いていた「コイル包装仕様表示」を、Rust の EXE 1 つ（`コイル包装仕様表示.exe`）に移した記録です。
移す前の最後の版は枝 `before-rust`（5b48522）にあります。

- 進め方: 前の版の答えを見本（`core/tests/golden/`）に固め、同じ入力で Rust の答えと 1 文字ずつ比べた。見本を取った道具は 66b52f7 と 6f743c7 の `tools/golden/` にあります。
- 見本のデータはすべて架空です。共有DB・共有フォルダー・実データは、試験では使っていません。

## 1. 機能

| 機能 | 前の版（Python） | いま（Rust） | 確かめ方 |
|---|---|---|---|
| 起動・多重起動の防止・停止 | start_app.py / launch_guard.py / server.py / process_manager.py | `src-tauri/src/main.rs`、`core/src/launch.rs`・`instance.rs`・`control.rs` | `contract_check.ps1 -Strict`、`e2e/takeover.js`、`e2e/no_python.ps1` |
| 画面と API の道筋 | app/routes、app_core/web.py | `core/src/router.rs`（窓とブラウザ版で同じもの）、`web.rs`（ブラウザ版の待ち受け） | `golden.rs`（応答の本文・状態・ヘッダー） |
| 包装仕様表示（一覧・検索・詳細・№） | coilmaster_service.py | `form.rs` | `golden.rs` |
| 文字の比較・検索・半角化（VBA と同じ規則） | vba_compat.py | `vba.rs`（Windows の日本語比較をそのまま呼ぶ） | `golden.rs`、Windows では `parts.rs`（前の版が Windows で出した答え `nls.json` と全組合せ） |
| マスタ整備（条件削除・重複削除・93列目） | sheet_cleaning_service.py | `sheet.rs`・`maintenance.rs`・`csvio.rs`・`cp932.rs` | `golden.rs`（保存した CSV はバイト単位） |
| 設定の画面と保存 | settings_store.py | `config.rs`・`settings_file.rs` | `golden.rs`（設定ファイルはバイト単位） |
| SQLite の読込 | sqlite_repository.py | `sqlite.rs`（SQLite は EXE に組み込み） | `golden.rs`、`parts.rs`（書き込み中の待ち・読み取り専用・WAL） |
| Access の読込 | cscript → VBScript → ADODB → ACE | 同じ VBScript を EXE に組み込み、同じ引数で動かす（`access.rs`） | `golden.rs`（出力の読み方）、`parts.rs`（Windows で .mdb を通し） |
| 画面の接続の見張り・自動終了 | client_monitor.py | `monitor.rs` | `golden.rs`（時刻を進めた経過） |
| ログ・出来事の記録・片付け・検索 | log_output.py ほか | `logout.rs` | `golden.rs`、`parts.rs` |
| 診断起動 | start.bat → `--diagnose` | start.bat → `--browser --diagnose`（窓を出さない確認だけなら `--check`） | 手元・Actions |
| VBA との照合 | tools/verify_against_vba.py | `--verify <フォルダー>`（`verify.rs`） | `golden.rs`（一致・不一致・空のレポート） |
| HTML・CSS・JavaScript | app/templates、app/static | `web/`（EXE に組み込み） | `e2e/screen.js` |

## 2. データ

形・場所・名前は変えていません。前の版の設定・ログ・出力を、そのまま読みます（`e2e/takeover.js`）。

| もの | 場所 | 扱い |
|---|---|---|
| 設定 | EXE と同じフォルダーの `config\*.json` | 読む。`coilmaster.json` の№の一覧・DB の場所は画面から保存（変更した項目だけ書き換え、控えを残す） |
| 端末ごとの場所 | `%LOCALAPPDATA%\CoilPackagingSpec\` | 前の版と同じ。`logs`・`work\output`・`backup`・`runtime` |
| 包装仕様マスタ（SQLite / Access） | 設定の `db_folder` + `db_file` | 読むだけ |
| 整備の保存先 | `work\output`（設定で変更可） | 名前の付け方・文字コード・改行とも同じ。画面からのダウンロードは無い |
| ログ | `<出力パス>\coilspec\`、届かなければ端末の `logs\coilspec\` | 同じ決まり。消すのはこのツールの、この PC の古いものだけ |
| ブラウザーに残す値 | `localStorage` は前から使っていない（`sessionStorage` だけ） | 移すものは無い |

## 3. 外とのつながり

- 共有フォルダーの SQLite（または Access）… 読むだけ
- 包装仕様書の閲覧ページ（設定 `target_url`）… 既定のブラウザーで開く
- ランチャー … [連携契約 v1](連携契約_v1.md)
- Access を読む設定のときだけ `cscript.exe` と ACE OLE DB
- 窓の表示に WebView2（Windows 10/11 に付いている。無い PC は `Start.vbs` のブラウザ版を使う）

## 4. 自分で決めたことと理由

| 決めたこと | 理由 |
|---|---|
| 版は `src-tauri/Cargo.toml` の 1 か所だけで決める。画面・ログ・通知・EXE のプロパティ・配る zip の名前はそこから作る。`app_config.json` からは `version` を無くした（残っていても使わない） | 契約 v1 の版は EXE の版。`config\` は入れ替えずに使うため、そこに版を書くと食い違う |
| `Start.vbs`・`start.bat` はブラウザ版、EXE を直接開くと窓 | これまでの入口の見え方を変えない |
| ポートは毎回 OS に任せる。設定の `host`・`port`・`port_fallback_count`・`startup_timeout_sec` は無視 | 固定ポートを使わない決まり |
| 窓は閉じたら終わる。ブラウザ版は前の版と同じ見張り（全部閉じて 30 分など） | 窓は閉じたことが確実に分かる |
| 「保存していない」= №や場所の書きかけ、整備で行を変えたあと保存していないとき。CSV を取り込んだだけは含めない | 失って困るものだけで `--stop` を止める |
| 前の版が動いているときは開かず、`--status` で見つけ、`--stop` で止められる | 同じデータの持ち主を 2 つにしない |
| 見本データは架空のもの（`core/tests/golden/sample.tsv`）に入れ替え、照合用の言葉も架空にした | 納入先に見える名前を置かない |
| `.gitattributes` を「どのファイルも変換しない」にした | 見本はバイト単位で比べる。Windows で取り出すと改行が変わる |

## 5. 前の版と違うところ（わざと）

| 違い | 理由 |
|---|---|
| 状態の画面・`/api/health`・`/api/status` から Python の項目が無くなり、「動かし方」（ブラウザ版・デスクトップ版）になった | Python が無い |
| ログに、選んだ行の納入先などの値と検索の言葉を書かない（文字数だけ。包装仕様書№は書く） | 納入先をログに書かない決まり |
| `stop.bat` の終了コードは契約 v1 と同じ（0 = 止めた・動いていない、3 = 処理中か未保存、1 = 失敗。前の版は失敗が 2）。一時停止はしない（`/nopause` は付けても害は無い） | 契約 v1 |
| 待機画面（loading.html）と `config\launcher.ini` は無くなった | EXE がすぐ開く。Python を探す必要が無い |
| 壊れた JSON や文字コードの誤りの説明で、英語の部分が無い・違うことがある | 部品の違い。日本語の案内は同じ |
| 照合ツールの表示の「Python」は「EXE」 | 呼び名だけ |

## 6. いまの動きに合わせたもの（前の版の側の癖）

- 小数の丸めが、ちょうど半分のとき偶数に寄る
- Shift_JIS で保存するとき、一部の記号（`¢ £ ¬ ‖ − 〜`）と拡張漢字（NEC 選定）が、前の版と同じバイトになる

## 7. 確かめた結果（2026-12-31）

| 確認 | 結果 |
|---|---|
| 前の版の答えとの突き合わせ（`golden.rs`、手元と Windows） | 全部一致 |
| 文字の比較・検索・半角化（Windows、237 語の全組合せ × 2 通りの設定） | 全部一致 |
| cscript → VBScript → ADODB の読込（Windows、.mdb） | 合格 |
| 連携契約 v1（`-Strict`、窓とブラウザ版） | 23 項目 合格・不合格 0・確かめていない 0 |
| 画面の操作 | ブラウザ版 33 項目・窓 34 項目 合格 |
| 前の版（Python）からの引き継ぎ | 19 項目 合格 |
| Python の無い状態での `Start.vbs`・EXE の起動 | 合格 |

確かめたあと、Python のコード・試験・`loading.html`・`launcher.ini.sample`・`requirements.txt` を取り除きました（残りは枝 `before-rust`）。

## 7-2. 2.0.1 で直したこと

| 直したこと | 中身 |
|---|---|
| 起動した直後（マスタの読込中）の停止 | `--stop` は、見るだけのマスタ読込では断らない。画面の答えと読込の終わりを最長 8 秒待ってから止める。整備・保存の処理中と未保存は、これまでどおり 3 で断る。画面が答えず、保存していない整備が残っているときも断る |
| 閉じた画面を数え直す | 合図に通し番号と「ページを離れる途中か」を付けた。「閉じた」と前後して「裏に回った」が届いても閉じたまま。「戻る」・再読み込みで戻った画面は開いていると数える |
| 別のページへ移ったあとに前のページが「裏の画面」として残り、自動で終わらない | 離れたページは閉じたと数える（書きかけがある場合だけは残す） |
| 保存していない整備を残して画面を閉じた | 自動では終わらない（閉じたタブを開き直せば続きができる。`--stop` では止まる） |
| 版の番号が設定と EXE で違う | 上の表のとおり 1 か所にした |

確かめる道具は `e2e/life.js`（本物の Edge）と `core/tests/visits.rs`。

## 8. 実機待ち

| 項目 | 見てほしいこと |
|---|---|
| 共有フォルダーの SQLite | `start.bat --check` で件数・整合性が OK になる。一覧が前の版と同じ |
| Access を読む設定（使う場合だけ） | ACE と `.accdb` で読める。Actions には ACE が無く、.mdb（Jet）でしか確かめていない |
| VBA との照合 | `--verify`（[検証手順](検証手順.md)）。前の版でも未実施のまま |
| ラインPC の WebView2 | EXE を直接開いて窓が出る。出なければ `Start.vbs` を使う |
| スリープ・長い放置 | ブラウザ版が、復帰後もそのまま使え、勝手に終わらない |
| ログの出力パス（共有） | 設定した場所に書ける。共有が切れたら端末側、戻ると共有側 |
| 閲覧ページ | ［コピーして閲覧を開く］で社内のページが開く |
| ランチャーからの起動・停止 | 実際のランチャーに登録して動く |
| ウイルス対策ソフト | 署名の無い EXE が止められない |
