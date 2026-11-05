"""Web サーバーだけを起動する（起動監視と Web 処理の境界）。

通常は launch_guard（start_app.py）から起動される。直接実行も可能:
    python server.py --console
終了コード: 0=正常終了 2=設定エラー 3=多重起動 4=ポート使用中 5=想定外エラー
"""
import sys

sys.dont_write_bytecode = True  # pycache の保存先を決めるまで共有フォルダーへ書かない

from pathlib import Path  # noqa: E402

APP_ROOT = Path(__file__).resolve().parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from app_core.bootstrap import setup_pycache  # noqa: E402

setup_pycache(APP_ROOT)

import argparse  # noqa: E402
import os  # noqa: E402
import secrets  # noqa: E402
import signal  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import traceback  # noqa: E402
import uuid  # noqa: E402

EXIT_OK = 0
EXIT_CONFIG = 2
EXIT_ALREADY = 3
EXIT_PORT = 4
EXIT_ERROR = 5


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Web サーバー")
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--instance-id", default=None)
    ap.add_argument("--console", action="store_true", help="ログをコンソールにも出す（診断用）")
    args = ap.parse_args(argv)

    from app_core.client_monitor import ClientMonitor
    from app_core.config import ConfigError, load_app_config
    from app_core.context import CoreContext
    from app_core.instance import base_url, remove_instance_info, write_instance_info
    from app_core.jobs import JobTracker
    from app_core.log_output import StreamToLog, create_log_output, start_cleanup_thread
    from app_core.logging_setup import setup_logging
    from app_core.paths import RuntimePaths
    from app_core.web import AppHTTPServer
    from app_core.winapi import NamedLock, process_start_time

    try:
        cfg = load_app_config()
    except ConfigError as exc:
        print("設定エラー: %s" % exc, file=sys.stderr)
        return EXIT_CONFIG

    paths = RuntimePaths(cfg.app_id).ensure()
    output = create_log_output(cfg, paths)
    loggers = setup_logging(output, ["server", "monitor", "app"], cfg.log_level, console=args.console)
    log = loggers["server"]
    if not args.console:
        _redirect_std_streams(output, StreamToLog)
    port = cfg.port if args.port is None else args.port
    instance_id = args.instance_id or uuid.uuid4().hex
    log.info("=== サーバー起動開始 pid=%d python=%s (%s) app_root=%s port=%d instance=%s",
             os.getpid(), sys.executable, sys.version.split()[0], APP_ROOT, port, instance_id[:8])
    lst = output.status()
    log.info("ログの出力先: %s（%s）%s", lst["current_dir"], "出力パス" if lst["using"] == "shared" else "この端末のローカル",
             (" ※ " + lst["last_error"]) if lst["last_error"] else "")
    start_cleanup_thread(output, log)

    lock = NamedLock(cfg.app_id + "_server", paths.runtime)
    if not lock.acquire():
        log.error("同じアプリのサーバーが既に起動しています（多重起動のため中止）")
        output.close()
        return EXIT_ALREADY

    httpd = None
    monitor = None
    reason = {"text": "不明"}
    try:
        jobs = JobTracker()
        stopping = threading.Event()

        def request_shutdown(why: str) -> None:
            if stopping.is_set():
                return
            reason["text"] = why
            stopping.set()
            log.info("停止要求: %s", why)

            def _stop() -> None:
                time.sleep(0.2)  # 停止 API の応答を返してから止める
                if httpd is not None:
                    httpd.shutdown()

            threading.Thread(target=_stop, name="shutdown", daemon=True).start()

        monitor = ClientMonitor(cfg.monitor, jobs, loggers["monitor"], on_auto_exit=request_shutdown)
        core = CoreContext(cfg, paths, loggers, jobs, monitor, instance_id, secrets.token_urlsafe(24),
                           request_shutdown, log_output=output, events=output.events)
        core.stage = "prepare"
        try:
            from app import create_app

            web = create_app(core)
        except ConfigError as exc:
            log.error("設定エラー: %s", exc)
            return EXIT_CONFIG
        try:
            httpd = AppHTTPServer((cfg.host, port), web)
        except OSError as exc:
            log.error("ポート %d で待ち受けできません（使用中の可能性）: %s", port, exc)
            return EXIT_PORT
        actual_port = int(httpd.server_address[1])
        core.port = actual_port
        web.set_bound_port(actual_port)
        url = base_url(cfg.host, actual_port)
        write_instance_info(paths, {
            "app_id": cfg.app_id,
            "instance_id": instance_id,
            "pid": os.getpid(),
            "port": actual_port,
            "url": url,
            "token": core.token,
            "python": sys.executable,
            "app_root": str(APP_ROOT),
            "server_script": str(APP_ROOT / "server.py"),
            "started_at": time.strftime("%Y/%m/%d %H:%M:%S"),
            "pid_start": process_start_time(os.getpid()),   # PID の使い回しと区別するための起動時刻
            "written_at": time.time(),
            "state": "ready",
        })

        def on_signal(signum, frame):  # noqa: ARG001
            request_shutdown("シグナル受信(%s)" % signum)

        for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
            if hasattr(signal, name):
                try:
                    signal.signal(getattr(signal, name), on_signal)
                except (ValueError, OSError):
                    pass

        monitor.start()
        core.ready = True
        core.stage = "ready"
        log.info("Webサーバー起動完了 %s", url)
        core.record("サーバー起動", True, url=url, port=actual_port, python=sys.version.split()[0],
                    app_root=str(APP_ROOT), log_dir=output.status()["current_dir"])
        httpd.serve_forever(poll_interval=0.5)
        return EXIT_OK
    except Exception:
        reason["text"] = "想定外の例外"
        log.error("サーバーで想定外の例外\n%s", traceback.format_exc())
        return EXIT_ERROR
    finally:
        if monitor is not None:
            monitor.stop()
        if httpd is not None:
            httpd.server_close()
        remove_instance_info(paths, only_pid=os.getpid())
        lock.release()
        log.info("=== サーバー終了 理由=%s", reason["text"])
        output.events.record("サーバー終了", reason["text"] != "想定外の例外", reason=reason["text"])
        output.close()


def _redirect_std_streams(output, stream_cls) -> None:
    """起動処理から受け取った標準出力のファイルを閉じ、以後の出力はログへ書く。

    起動直後に落ちたとき（ログの準備より前）の出力は、起動処理が用意したファイルに残る。
    ログの準備ができたら、そのファイル（共有フォルダーの場合あり）を開いたままにしない。"""
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        for fd in (1, 2):
            try:
                os.dup2(devnull, fd)
            except OSError:
                pass
        os.close(devnull)
    except OSError:
        pass
    sys.stdout = stream_cls(output.writer, label="stdout")
    sys.stderr = stream_cls(output.writer, label="stderr")


if __name__ == "__main__":
    sys.exit(main())
