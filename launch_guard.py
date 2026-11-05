"""多重起動・既存インスタンス・サーバープロセスの管理（基盤仕様書 2.3 / 2.4）。

ensure_server() の流れ
  1. 起動処理どうしの同時実行を防ぐ（launcher ロック）
  2. 既存インスタンスを確認
       応答あり（app_id 一致）       → そのまま利用（新しいサーバーは起動しない）
       プロセスあり・応答なし        → 起動途中とみなして待つ／応答しなければエラー
       プロセスなし（異常終了の痕跡） → 記録を削除して新規起動
  3. ポートを選ぶ（使用中なら予備ポートへ）
  4. server.py を起動し、/api/health の応答（app_id と instance_id の一致）で完了判定
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Callable, Optional

from app_core.config import AppConfig
from app_core.instance import (base_url, port_is_free, probe_health, read_instance_info,
                               remove_instance_info, write_instance_info)
from app_core.launch_status import LaunchStatus
from app_core.paths import APP_ROOT, RuntimePaths
from app_core.winapi import (CREATE_NEW_PROCESS_GROUP, DETACHED_PROCESS, IS_WINDOWS, NamedLock,
                             hidden_creationflags, pid_alive, process_command_line, process_start_time)

SERVER_SCRIPT = APP_ROOT / "server.py"
EXIT_PORT = 4
EXIT_ALREADY = 3
HUNG_WAIT_SEC = 5.0          # 前回のサーバーが本当に残っていて、これだけ応答が無ければ終わらせて起動し直す
START_TIME_TOLERANCE = 2.0   # 起動時刻の比較の許容（秒）


class LaunchError(Exception):
    pass


def is_our_server(pid: int) -> bool:
    """PID が本アプリの server.py か（コマンドラインで本人確認）。"""
    cmd = process_command_line(pid)
    if not cmd:
        return False
    norm = cmd.replace("/", "\\").lower() if IS_WINDOWS else cmd
    target = str(SERVER_SCRIPT).replace("/", "\\").lower() if IS_WINDOWS else str(SERVER_SCRIPT)
    return target in norm


def record_owner(info: dict) -> str:
    """記録（instance.json）の PID が、記録を書いたサーバー本人か。

    戻り値 "ours"（本人が動いている）/ "gone"（終了済み、または PID が別のプログラムに使い回された）。
    Windows は PID を使い回すため、PC の再起動後に別のプログラムが同じ番号を持つことがある。
    番号と起動時刻の両方が合うときだけ本人とみなす。起動時刻が入っていない前の版の記録は
    「記録を書いた時刻より後に起動したプロセスは本人ではない」と判断する。"""
    pid = int(info.get("pid") or 0)
    if not pid or not pid_alive(pid):
        return "gone"
    started = process_start_time(pid)
    recorded = info.get("pid_start")
    if started is not None and isinstance(recorded, (int, float)):
        return "ours" if abs(started - recorded) <= START_TIME_TOLERANCE else "gone"
    if started is not None:
        written = info.get("written_at")
        if not isinstance(written, (int, float)):
            written = _file_mtime(info.get("_path"))
        if written is not None and started > written + START_TIME_TOLERANCE:
            return "gone"
    # 起動時刻が分からない・前の版の記録で判断がつかない場合は、コマンドラインで本人確認する
    return "ours" if is_our_server(pid) else "gone"


def _file_mtime(path) -> Optional[float]:
    try:
        return os.path.getmtime(str(path)) if path else None
    except OSError:
        return None


def terminate_pid(pid: int) -> bool:
    """本人確認済みのサーバーを終わらせる。終わったら True。"""
    if IS_WINDOWS:  # pragma: no cover
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                       creationflags=hidden_creationflags())
    else:
        import signal
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.kill(pid, sig)
            except OSError:
                pass
            for _ in range(20):
                if not pid_alive(pid):
                    return True
                time.sleep(0.1)
    for _ in range(20):
        if not pid_alive(pid):
            return True
        time.sleep(0.25)
    return not pid_alive(pid)


def _matches(health: Optional[dict], cfg: AppConfig, instance_id: Optional[str] = None) -> bool:
    if not health or health.get("app_id") != cfg.app_id:
        return False
    if instance_id and health.get("instance_id") != instance_id:
        return False
    return bool(health.get("ready"))


def wait_ready(url: str, cfg: AppConfig, instance_id: Optional[str], timeout: float,
               proc: Optional[subprocess.Popen] = None) -> Optional[dict]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            return None
        h = probe_health(url, timeout=1.0)
        if _matches(h, cfg, instance_id):
            return h
        time.sleep(0.25)
    return None


def pythonw_for(python_exe: str) -> str:
    """コンソールを出さない pythonw.exe があれば使う。"""
    p = Path(python_exe)
    if IS_WINDOWS and p.name.lower() == "python.exe":
        cand = p.with_name("pythonw.exe")
        if cand.is_file():
            return str(cand)
    return python_exe


def stdout_log_path(cfg: AppConfig, paths: RuntimePaths) -> Path:
    """サーバーが起動直後に落ちたときの出力の置き場所（<ツールID>_サーバー出力_<PC>_<日付>.log）。

    出力パスに届けばそこ、届かなければこの端末のローカル logs\\<ツールID>\\。
    サーバーはログの準備ができるとこのファイルを閉じる（開いたままにしない）。"""
    from app_core.log_output import KIND_STDOUT, LogDestination
    dest = LogDestination(cfg.log_tool_id, cfg.log_output_dir, paths.logs, cfg.log_shared_retry_sec)
    return dest.open_stream_path(KIND_STDOUT)


def spawn_server(python_exe: str, port: int, instance_id: str, paths: RuntimePaths, console: bool,
                 stdout_path: Optional[Path] = None) -> subprocess.Popen:
    args = [python_exe, str(SERVER_SCRIPT), "--port", str(port), "--instance-id", instance_id]
    env = dict(os.environ)
    env["PYTHONPYCACHEPREFIX"] = str(paths.pycache)
    env["PYTHONIOENCODING"] = "utf-8"
    if console:
        args.append("--console")
        return subprocess.Popen(args, cwd=str(APP_ROOT), env=env)
    try:
        stdout = open(str(stdout_path), "ab") if stdout_path is not None else open(os.devnull, "ab")
    except OSError:
        stdout = open(os.devnull, "ab")   # ログが書けなくても起動は止めない
    try:
        flags = (DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP) if IS_WINDOWS else 0
        kwargs = {}
        if not IS_WINDOWS:
            kwargs["start_new_session"] = True
        return subprocess.Popen(args, cwd=str(APP_ROOT), env=env, stdin=subprocess.DEVNULL, stdout=stdout,
                                stderr=subprocess.STDOUT, creationflags=flags, close_fds=True, **kwargs)
    finally:
        stdout.close()


def ensure_server(cfg: AppConfig, paths: RuntimePaths, status: LaunchStatus, log: logging.Logger,
                  python_exe: Optional[str] = None, console: bool = False,
                  on_spawn: Optional[Callable[[subprocess.Popen], None]] = None) -> str:
    """サーバーが使える状態にして URL を返す。失敗時は LaunchError。"""
    python_exe = python_exe or sys.executable
    lock = NamedLock(cfg.app_id + "_launcher", paths.runtime)
    got = lock.acquire()
    try:
        if not got:
            log.info("別の起動処理が実行中のため、その完了を待ちます")
            deadline = time.monotonic() + cfg.startup_timeout_sec
            while time.monotonic() < deadline:
                info = read_instance_info(paths)
                if info and _matches(probe_health(info.get("url", ""), 1.0), cfg):
                    return info["url"]
                time.sleep(0.5)
            raise LaunchError("別の起動処理が完了しませんでした。しばらく待ってから再度起動してください。")

        # ---- 既存インスタンスの確認 ----
        info = read_instance_info(paths)
        if info:
            url = str(info.get("url", ""))
            h = probe_health(url, 1.5) if url else None
            if h and h.get("app_id") == cfg.app_id:
                if not h.get("ready"):
                    h = wait_ready(url, cfg, h.get("instance_id"), cfg.startup_timeout_sec)
                    if not h:
                        raise LaunchError("既存のサーバーの準備が完了しません。stop.bat で停止してから起動し直してください。")
                log.info("既存インスタンスを使用 pid=%s url=%s", info.get("pid"), url)
                return url
            pid = int(info.get("pid") or 0)
            info["_path"] = str(paths.instance_file)
            owner = record_owner(info)
            if owner == "ours":
                log.info("前回のサーバーが残っています pid=%d。%.0f 秒だけ応答を待ちます", pid, HUNG_WAIT_SEC)
                status.update("connect", detail="前回のサーバー(PID=%d)の応答を確認しています" % pid)
                deadline = time.monotonic() + HUNG_WAIT_SEC
                answered = None
                while time.monotonic() < deadline and pid_alive(pid):
                    answered = probe_health(url, 1.0) if url else None
                    if answered:
                        break
                    time.sleep(0.5)
                if answered and answered.get("app_id") == cfg.app_id:
                    # 応答はある（起動途中など）→ 準備完了まで待つ
                    if wait_ready(url, cfg, info.get("instance_id"), cfg.startup_timeout_sec):
                        log.info("前回のサーバーを使用 pid=%d url=%s", pid, url)
                        return url
                    raise LaunchError("前回のサーバー（PID=%d）の準備が完了しません。stop.bat で停止してから起動し直してください。" % pid)
                if pid_alive(pid):
                    log.warning("前回のサーバー pid=%d が %.0f 秒応答しないため終わらせて起動し直します", pid, HUNG_WAIT_SEC)
                    if not terminate_pid(pid):
                        raise LaunchError("応答しない前回のサーバー（PID=%d）を終わらせられませんでした。PC を再起動してください。" % pid)
            else:
                log.info("前回の記録が残っていました（pid=%s は終了済み、または別のプログラムが同じ番号を使用）。"
                         "記録を片付けて起動します", pid)
            remove_instance_info(paths)

        # ---- ポート選択と起動 ----
        ports = [cfg.port + i for i in range(cfg.port_fallback_count + 1)]
        last_reason = ""
        for port in ports:
            url = base_url(cfg.host, port)
            h = probe_health(url, 0.8)
            if h and h.get("app_id") == cfg.app_id and h.get("ready"):
                log.info("ポート %d で同じアプリが応答しています（記録なし）。これを使用します", port)
                return url
            if not port_is_free(cfg.host, port):
                log.info("ポート %d は他のアプリが使用中です", port)
                last_reason = "ポート %d が使用中" % port
                continue
            instance_id = uuid.uuid4().hex
            exe = python_exe if console else pythonw_for(python_exe)
            status.update("prepare", detail="Web サーバーを起動しています（ポート %d）" % port)
            started = time.monotonic()
            out_path = stdout_log_path(cfg, paths)
            proc = spawn_server(exe, port, instance_id, paths, console, out_path)
            if on_spawn:
                on_spawn(proc)
            log.info("サーバー起動 pid=%d port=%d python=%s", proc.pid, port, exe)
            write_instance_info(paths, {"app_id": cfg.app_id, "instance_id": instance_id, "pid": proc.pid,
                                        "port": port, "url": url, "state": "starting",
                                        "server_script": str(SERVER_SCRIPT),
                                        "pid_start": process_start_time(proc.pid), "written_at": time.time()})
            status.update("connect", detail="応答を確認しています（PID=%d）" % proc.pid)
            h = wait_ready(url, cfg, instance_id, cfg.startup_timeout_sec, proc)
            if h:
                log.info("起動確認OK pid=%d 所要=%.1f秒", proc.pid, time.monotonic() - started)
                return url
            code = proc.poll()
            if code == EXIT_PORT:
                log.info("ポート %d の待受けに失敗。次のポートを試します", port)
                last_reason = "ポート %d の待受けに失敗" % port
                continue
            if code == EXIT_ALREADY:
                raise LaunchError("同じアプリのサーバーが既に起動しています（応答を確認できません）。stop.bat で停止してから起動し直してください。")
            if code is not None:
                raise LaunchError("Web サーバーが起動直後に終了しました（終了コード %s）。ログ %s と、同じフォルダーのサーバーのログを確認してください。" % (code, out_path))
            raise LaunchError("起動確認がタイムアウトしました（%d 秒）。ログ %s のフォルダーにあるサーバーのログを確認してください。" % (cfg.startup_timeout_sec, out_path))
        raise LaunchError("使用できるポートがありません（%s）。config/app_config.json の port を変更してください。" % last_reason)
    finally:
        if got:
            lock.release()
