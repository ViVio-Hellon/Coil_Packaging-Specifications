"""Python 側の起動開始点（基盤仕様書 2.1）。

アプリ本体を読む前に実行環境を整え、launch_guard でサーバーを確保する。

  通常起動（Start.vbs から）: pythonw start_app.py --from-vbs
  診断起動（start.bat から）: python  start_app.py --diagnose
      → 環境チェックを表示し、サーバーをこのコンソールで動かす（ログが見える）
  終了コード: 0=成功 1=実行環境エラー 2=起動失敗
"""
import sys

sys.dont_write_bytecode = True  # pycache の保存先を決めるまで共有フォルダーへ書かない

MIN_PYTHON = (3, 8)

if sys.version_info < MIN_PYTHON:  # 古い Python では以降の構文が読めないことがあるため最初に判定
    sys.stderr.write("Python %d.%d 以上が必要です（現在 %s）\n" % (MIN_PYTHON + (sys.version.split()[0],)))
    sys.exit(1)

from pathlib import Path  # noqa: E402

APP_ROOT = Path(__file__).resolve().parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from app_core.bootstrap import setup_pycache  # noqa: E402

PYCACHE = setup_pycache(APP_ROOT)

import argparse  # noqa: E402
import os  # noqa: E402
import platform  # noqa: E402
import shutil  # noqa: E402
import time  # noqa: E402
import traceback  # noqa: E402
import webbrowser  # noqa: E402


def _print(diagnose: bool, text: str) -> None:
    if diagnose and sys.stdout is not None:
        try:
            print(text, flush=True)
        except UnicodeEncodeError:
            print(text.encode("cp932", "replace").decode("cp932"), flush=True)


def diagnose_checks(cfg, paths, log) -> bool:
    """診断起動時の追加チェック（DB 読込まで確認する）。"""
    ok = True
    from app_core.winapi import IS_WINDOWS
    _print(True, "\n[診断] 業務設定・データベース接続を確認します")
    try:
        from app.settings import load_coilmaster_settings, load_maintenance_settings, load_vba_compat_settings
        st = load_coilmaster_settings()
        compat = load_vba_compat_settings()
        load_maintenance_settings()
        _print(True, "  業務設定: OK（data_source=%s / lb1_index_mode=%s）" % (st.data_source, st.lb1_index_mode))
    except Exception as exc:  # 設定エラーは内容を表示
        _print(True, "  業務設定: NG  %s" % exc)
        return False
    from app.services.vba_compat import create_engine
    try:
        eng = create_engine(compat.locale, compat.instr_mode, compat.strconv_mode, compat.trim_chars,
                            compat.text_engine, compat.dict_mode)
        _print(True, "  文字列比較: %s" % eng.describe())
        if eng.name != "windows-nls":
            _print(True, "  ※ Windows NLS API が使えないため近似動作です（VBA と並び順等が一致しない可能性）")
            ok = ok and not IS_WINDOWS
    except Exception as exc:
        _print(True, "  文字列比較: NG  %s" % exc)
        ok = False
    if st.data_source == "sqlite":
        ok = _diagnose_sqlite(st, log) and ok
    elif st.data_source == "access":
        _print(True, "  DB パス: %s" % st.db_path)
        _print(True, "  DB ファイル: %s" % ("あり" if os.path.exists(st.db_path) else "見つからない／アクセス不可"))
        from app.repositories.access_repository import AccessReadError, AccessTableReader
        reader = AccessTableReader(paths.work, st.cscript_paths, st.cscript_timeout_sec, st.provider, log)
        try:
            t = reader.read_table(st.db_path, st.table_name)
            _print(True, "  Access 読込: OK  %d 件 / %d 項目 / %d ms" % (len(t.rows), len(t.field_names), t.read_ms))
            _print(True, "  項目: %s" % ", ".join(t.field_names))
            for w in t.warnings:
                _print(True, "  注意: %s" % w)
        except AccessReadError as exc:
            _print(True, "  Access 読込: NG  段階=%s Err=%s / %s" % (exc.stage, exc.number, exc.description))
            ok = False
    else:
        _print(True, "  データ: %s（開発・デモ用ファイル）" % st.dump_file)
    return ok


def _diagnose_sqlite(st, log) -> bool:
    import sqlite3

    from app.repositories.access_repository import AccessReadError
    from app.repositories.sqlite_repository import SqliteTableReader, file_signature

    _print(True, "  DB パス: %s" % st.db_path)
    _print(True, "  SQLite（Python 標準 sqlite3）: %s" % sqlite3.sqlite_version)
    exists = os.path.isfile(st.db_path)
    _print(True, "  DB ファイル: %s" % ("あり" if exists else "見つからない／アクセス不可"))
    if not exists:
        return False
    for suffix, text in (("-journal", "書き込み中、または書き込み途中で止まった跡（-journal）があります"),
                         ("-wal", "WAL モードのファイル（-wal）があります。共有フォルダーでは DELETE モードを推奨")):
        if os.path.exists(st.db_path + suffix):
            _print(True, "  注意: %s" % text)
    sig = file_signature(st.db_path)
    if sig and sig[2] < 0:
        _print(True, "  注意: SQLite のファイルとして認識できません（先頭の形式が違います）")
    reader = SqliteTableReader(st.sqlite_busy_timeout_sec, st.sqlite_retries, log, st.sqlite_retry_wait_sec)
    try:
        t = reader.read_table(st.db_path, st.table_name)
    except AccessReadError as exc:
        _print(True, "  SQLite 読込: NG  段階=%s / %s" % (exc.stage, exc.description))
        return False
    _print(True, "  SQLite 読込: OK  %d 件 / %d 項目 / %d ms（journal_mode=%s・読み取り専用）"
           % (len(t.rows), len(t.field_names), t.read_ms, t.extra.get("journal_mode", "")))
    _print(True, "  項目: %s" % ", ".join(t.field_names))
    for w in t.warnings:
        _print(True, "  注意: %s" % w)
    # ファイルが壊れていないか（読み取り専用の簡易検査。書き込みはしない）
    try:
        from app.repositories.sqlite_repository import sqlite_uri
        con = sqlite3.connect(sqlite_uri(st.db_path), uri=True, timeout=st.sqlite_busy_timeout_sec)
        try:
            res = [r[0] for r in con.execute("PRAGMA quick_check").fetchall()]
        finally:
            con.close()
        _print(True, "  整合性（quick_check）: %s" % ("OK" if res == ["ok"] else "NG  " + " / ".join(res[:5])))
        if res != ["ok"]:
            return False
    except sqlite3.Error as exc:
        _print(True, "  整合性（quick_check）: 確認できません  %s" % exc)
    return True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="アプリ起動")
    ap.add_argument("--from-vbs", action="store_true", help="Start.vbs からの起動（ブラウザーは待機画面が担当）")
    ap.add_argument("--diagnose", action="store_true", help="診断起動")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args(argv)
    diag = args.diagnose
    t0 = time.monotonic()

    from app_core.config import ConfigError, load_app_config
    from app_core.launch_status import LaunchStatus
    from app_core.log_output import create_log_output
    from app_core.logging_setup import setup_logging
    from app_core.paths import RuntimePaths

    try:
        cfg = load_app_config()
    except ConfigError as exc:
        _print(True, "設定エラー: %s" % exc)
        if sys.stdout is None:  # pythonw では表示先が無いため、待機画面へ伝える
            try:
                import json as _json
                data = _json.load(open(APP_ROOT / "config" / "app_config.json", encoding="utf-8-sig"))
                from app_core.bootstrap import local_base_for
                st = LaunchStatus(local_base_for(str(data.get("app_id", "app"))) / "runtime" / "launch_status.js",
                                  "", "")
                st.update("env", "error", message="設定ファイルが壊れています: %s" % exc)
            except Exception:
                pass
        return 1

    paths = RuntimePaths(cfg.app_id).ensure()
    output = create_log_output(cfg, paths)
    try:
        return _run(args, cfg, paths, output, t0)
    finally:
        output.close()


def _run(args, cfg, paths, output, t0) -> int:
    from app_core.launch_status import LaunchStatus
    from app_core.logging_setup import setup_logging

    diag = args.diagnose
    log = setup_logging(output, ["launcher"], cfg.log_level, console=diag)["launcher"]
    log_dir = output.status()["current_dir"]
    status = LaunchStatus(paths.launch_status_js, cfg.app_name, log_dir)
    status.update("env")
    log.info("=== 起動開始 pid=%d mode=%s", os.getpid(), "diagnose" if diag else ("vbs" if args.from_vbs else "direct"))
    log.info("Python=%s (%s) / OS=%s / アプリ配置=%s / ローカル=%s / pycache=%s",
             sys.executable, sys.version.split()[0], platform.platform(), APP_ROOT, paths.base, PYCACHE)
    _print(diag, "=" * 60)
    _print(diag, "%s %s 診断起動" % (cfg.app_name, cfg.version))
    _print(diag, "=" * 60)
    _print(diag, "Python      : %s (%s)" % (sys.executable, sys.version.split()[0]))
    _print(diag, "OS          : %s" % platform.platform())
    _print(diag, "アプリ配置  : %s" % APP_ROOT)
    _print(diag, "ローカル領域: %s" % paths.base)
    lst = output.status()
    _print(diag, "ログ        : %s（%s）" % (log_dir, "出力パス" if lst["using"] == "shared" else "この端末のローカル"))
    if lst["output_dir"] and lst["using"] != "shared":
        _print(diag, "  ※ ログの出力パス %s に書けないため、ローカルに書きます（%s）" % (lst["output_dir"], lst["last_error"]))
    elif not lst["output_dir"]:
        _print(diag, "  ※ ログの出力パスが未設定です（config\\app_config.json の logging.output_dir）")
    _print(diag, "cscript     : %s" % (shutil.which("cscript") or "PATH 上に見つかりません"))

    if diag:
        if not diagnose_checks(cfg, paths, log):
            _print(True, "\n[診断] 問題があります。上の NG を確認してください（起動は続行します）")

    from launch_guard import LaunchError, ensure_server

    status.update("prepare")
    try:
        url = ensure_server(cfg, paths, status, log, console=diag)
    except LaunchError as exc:
        log.error("起動失敗: %s", exc)
        status.update("connect", "error", message=str(exc))
        _print(True, "\n起動失敗: %s\nログ: %s" % (exc, log_dir))
        return 2
    except Exception as exc:
        log.error("起動処理で想定外の例外\n%s", traceback.format_exc())
        status.update("prepare", "error", message="起動処理で想定外のエラー: %s" % exc)
        _print(True, "\n起動処理で想定外のエラー: %s\nログ: %s" % (exc, log_dir))
        return 2

    elapsed = time.monotonic() - t0
    status.update("ready", "ready", url=url)
    log.info("起動完了 url=%s 所要=%.1f秒", url, elapsed)
    _print(diag, "\n起動完了: %s（%.1f 秒）" % (url, elapsed))
    if not args.from_vbs and not args.no_browser:
        webbrowser.open(url)
    if diag:
        _print(True, "このウィンドウを閉じるとサーバーも停止します（診断モード）。Ctrl+C でも停止します。")
        _wait_foreground(paths, log)
    return 0


def _wait_foreground(paths, log) -> None:
    """診断モード: このコンソールで起動したサーバーが終わるまで待つ。"""
    from app_core.instance import read_instance_info
    from app_core.winapi import pid_alive
    info = read_instance_info(paths) or {}
    pid = int(info.get("pid") or 0)
    try:
        while pid and pid_alive(pid):
            time.sleep(1)
    except KeyboardInterrupt:
        log.info("診断モードを Ctrl+C で終了")


if __name__ == "__main__":
    sys.exit(main())
