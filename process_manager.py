"""対象アプリのサーバーだけを安全に停止する（基盤仕様書 2.8）。

  python process_manager.py stop [--force] [--timeout 15]
  python process_manager.py status

停止の手順
  1. 記録（runtime/instance.json）から URL・トークンを読み、アプリ自身へ正常終了を要求
     実行中の処理があれば確認する（--force で強制）
  2. 応答が無い／終了しない場合だけ、記録した PID を使う
     その前に、プロセスのコマンドラインが本アプリの server.py であることを確認
  3. Python をプロセス名で一括終了することはしない
"""
import sys

sys.dont_write_bytecode = True

from pathlib import Path  # noqa: E402

APP_ROOT = Path(__file__).resolve().parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from app_core.bootstrap import setup_pycache  # noqa: E402

setup_pycache(APP_ROOT)

import argparse  # noqa: E402
import time  # noqa: E402

from app_core.config import ConfigError, load_app_config  # noqa: E402
from app_core.instance import http_json, probe_health, read_instance_info, remove_instance_info  # noqa: E402
from app_core.logging_setup import setup_logging  # noqa: E402
from app_core.paths import RuntimePaths  # noqa: E402
from app_core.winapi import pid_alive  # noqa: E402


def _out(text: str) -> None:
    if sys.stdout is not None:
        print(text, flush=True)


def status(paths: RuntimePaths) -> int:
    info = read_instance_info(paths)
    if not info:
        _out("起動していません（記録なし）")
        return 1
    h = probe_health(str(info.get("url", "")), 1.5)
    _out("PID=%s URL=%s 応答=%s" % (info.get("pid"), info.get("url"), "あり" if h else "なし"))
    if h:
        try:
            _, st = http_json(str(info["url"]).rstrip("/") + "/api/status", timeout=3)
            mon = st.get("monitor_status", {})
            _out("接続中の画面=%s 実行中の処理=%s" % (mon.get("present"), [j.get("name") for j in mon.get("jobs", [])]))
        except OSError:
            pass
    return 0 if h else 1


def stop(paths: RuntimePaths, log, force: bool, timeout: float, interactive: bool) -> int:
    info = read_instance_info(paths)
    if not info:
        _out("起動していません（記録なし）")
        return 0
    pid = int(info.get("pid") or 0)
    url = str(info.get("url", ""))
    log.info("停止要求 pid=%s url=%s force=%s", pid, url, force)

    # 1. 正常終了を要求
    requested = False
    if url and probe_health(url, 1.5):
        payload = {"token": info.get("token"), "reason": "stop.bat", "force": force}
        try:
            code, data = http_json(url.rstrip("/") + "/api/shutdown", payload, timeout=5)
        except OSError as exc:
            code, data = 0, {"error": str(exc)}
        if code == 409 and not force:
            jobs = ", ".join(str(j.get("name")) for j in data.get("jobs", []))
            _out("処理を実行中です: %s" % jobs)
            if interactive and sys.stdin is not None and sys.stdin.isatty():
                ans = input("中断して停止しますか？ (y/N): ").strip().lower()
                if ans == "y":
                    return stop(paths, log, True, timeout, False)
            _out("停止を中止しました（--force で強制停止）")
            return 3
        requested = code == 200
        _out("正常終了を要求しました" if requested else "正常終了の要求に失敗しました（%s）" % data.get("error", code))

    if not requested:
        # 接続できない: 記録の PID が本人かを番号と起動時刻で確かめる（PID は使い回される）
        from launch_guard import record_owner
        info["_path"] = str(paths.instance_file)
        if record_owner(info) == "gone":
            remove_instance_info(paths, only_pid=pid)
            _out("前回の記録が残っていただけでした（PID %s は終了済み、または別のプログラム）。片付けました。Start.vbs で起動できます" % pid)
            log.info("記録の片付け pid=%s（本人ではない・終了済み）。片付けました。Start.vbs で起動できます", pid)
            return 0
        timeout = min(timeout, 5.0)     # 本人だが応答しない → 少しだけ待って強制停止

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not pid or not pid_alive(pid):
            remove_instance_info(paths, only_pid=pid)
            _out("停止しました")
            log.info("停止完了 pid=%s（正常終了）", pid)
            return 0
        time.sleep(0.3)

    # 2. 応答しない場合だけ PID で停止（番号と起動時刻・コマンドラインで本人確認つき）
    from launch_guard import record_owner, terminate_pid
    info["_path"] = str(paths.instance_file)
    if not pid_alive(pid) or record_owner(info) == "gone":
        remove_instance_info(paths, only_pid=pid)
        _out("停止しました（記録を片付けました。Start.vbs で起動できます）")
        log.info("記録の片付け pid=%s。片付けました。Start.vbs で起動できます", pid)
        return 0
    _out("応答がないため PID %d を強制停止します" % pid)
    log.warning("強制停止 pid=%d", pid)
    stopped = terminate_pid(pid)
    remove_instance_info(paths, only_pid=pid)
    _out("停止しました（強制）。Start.vbs で起動できます" if stopped else "停止できませんでした")
    log.info("強制停止 %s pid=%d", "完了" if stopped else "失敗", pid)
    return 0 if stopped else 2


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="アプリの停止・状態確認")
    ap.add_argument("command", choices=["stop", "status"])
    ap.add_argument("--force", action="store_true", help="実行中の処理があっても停止する")
    ap.add_argument("--timeout", type=float, default=15.0)
    args = ap.parse_args(argv)
    try:
        cfg = load_app_config()
    except ConfigError as exc:
        _out("設定エラー: %s" % exc)
        return 1
    paths = RuntimePaths(cfg.app_id).ensure()
    if args.command == "status":
        return status(paths)
    from app_core.log_output import create_log_output
    output = create_log_output(cfg, paths)
    try:
        log = setup_logging(output, ["stop"], cfg.log_level)["stop"]
        return stop(paths, log, args.force, args.timeout, interactive=True)
    finally:
        output.close()


if __name__ == "__main__":
    sys.exit(main())
