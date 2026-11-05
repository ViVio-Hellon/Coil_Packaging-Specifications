"""起動・多重起動防止・停止・自動終了の結合テスト（実際に server.py を別プロセスで起動）。"""
import json
import os
import socket
import subprocess
import sys
import time
import unittest

from tests.helpers import ROOT, TempEnv, null_logger, read_logs

from app_core.config import load_app_config
from app_core.instance import http_json, probe_health, read_instance_info, write_instance_info
from app_core.launch_status import LaunchStatus
from app_core.paths import RuntimePaths
from app_core.winapi import pid_alive


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class LauncherTest(unittest.TestCase):
    def setUp(self):
        self.port = free_port()
        self.env = TempEnv(app={"port": self.port, "startup_timeout_sec": 30, "port_fallback_count": 3}).__enter__()
        self.cfg = load_app_config()
        self.paths = RuntimePaths(self.cfg.app_id).ensure()
        self.status = LaunchStatus(self.paths.launch_status_js, self.cfg.app_name, str(self.paths.logs))
        self.log = null_logger("launcher")

    def tearDown(self):
        import process_manager

        process_manager.stop(self.paths, self.log, True, 10, interactive=False)
        self.env.__exit__(None, None, None)

    def ensure(self):
        from launch_guard import ensure_server

        return ensure_server(self.cfg, self.paths, self.status, self.log)

    def test_start_reuse_and_stop(self):
        url = self.ensure()
        h = probe_health(url)
        self.assertEqual(h["app_id"], self.cfg.app_id)
        info = read_instance_info(self.paths)
        self.assertEqual(info["state"], "ready")
        self.assertTrue(pid_alive(info["pid"]))
        status_js = self.paths.launch_status_js.read_text(encoding="ascii")
        self.assertIn("__launchStatus", status_js)

        # 2 回目の起動は既存インスタンスを使う（新しいサーバーを起動しない）
        url2 = self.ensure()
        self.assertEqual(url, url2)
        self.assertEqual(probe_health(url2)["instance_id"], h["instance_id"])

        # サーバーを直接もう 1 つ起動しても多重起動防止で終了コード 3
        proc = subprocess.run([sys.executable, str(ROOT / "server.py"), "--port", str(free_port())],
                              capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 3)

        import process_manager

        self.assertEqual(process_manager.stop(self.paths, self.log, False, 15, interactive=False), 0)
        self.assertIsNone(probe_health(url))
        self.assertFalse(pid_alive(info["pid"]))
        self.assertIsNone(read_instance_info(self.paths))
        log = read_logs(self.paths.logs, "サーバー")
        self.assertIn("サーバー終了 理由=stop.bat", log)
        # 出来事の記録（jsonl）と、前の名前のファイルを作らないこと
        rec = [json.loads(line) for line in read_logs(self.paths.logs, "記録", "jsonl").splitlines()]
        self.assertEqual([r["event"] for r in rec if r["event"].startswith("サーバー")][-2:], ["サーバー起動", "サーバー終了"])
        self.assertEqual(rec[-1]["detail"]["reason"], "stop.bat")
        for old in ("server.log", "app.log", "monitor.log", "launcher.log", "server_stdout.log"):
            self.assertFalse((self.paths.logs / old).exists(), old)

    def test_stale_record_is_cleaned(self):
        write_instance_info(self.paths, {"pid": 999999, "url": "http://127.0.0.1:1/", "instance_id": "old",
                                         "state": "ready"})
        url = self.ensure()
        self.assertIsNotNone(probe_health(url))
        self.assertNotEqual(read_instance_info(self.paths)["instance_id"], "old")

    def test_port_in_use_falls_back(self):
        blocker = socket.socket()
        blocker.bind(("127.0.0.1", self.port))
        blocker.listen(1)
        try:
            url = self.ensure()
            self.assertNotIn(":%d/" % self.port, url)
            self.assertIsNotNone(probe_health(url))
        finally:
            blocker.close()

    # ------------------------------------------------------------------ PID の使い回し（再起動後に残った記録）
    def sleeper(self):
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(lambda: (p.kill(), p.wait()))
        return p

    def test_stop_cleans_record_of_reused_pid(self):
        """記録の PID を別のプログラムが使っている → そのプログラムは止めず、記録だけ片付けて正常終了。"""
        from app_core.winapi import process_start_time
        other = self.sleeper()
        write_instance_info(self.paths, {"pid": other.pid, "url": "http://127.0.0.1:1/", "token": "x",
                                         "pid_start": process_start_time(other.pid) - 3600, "written_at": time.time() - 3600})
        import process_manager
        rc = process_manager.stop(self.paths, self.log, False, 15, interactive=False)
        self.assertEqual(rc, 0)
        self.assertTrue(pid_alive(other.pid))                 # 関係のないプログラムは止めない
        self.assertIsNone(read_instance_info(self.paths))     # 記録は片付けた

    def test_stop_cleans_old_format_record(self):
        """起動時刻が入っていない前の版の記録: 記録を書いた後に起動したプロセスは本人ではない。"""
        write_instance_info(self.paths, {"pid": 0, "url": "http://127.0.0.1:1/", "token": "x"})
        old = time.time() - 3600
        os.utime(str(self.paths.instance_file), (old, old))
        other = self.sleeper()
        info = json.loads(self.paths.instance_file.read_text(encoding="utf-8"))
        info["pid"] = other.pid
        self.paths.instance_file.write_text(json.dumps(info), encoding="utf-8")
        os.utime(str(self.paths.instance_file), (old, old))
        import process_manager
        t0 = time.monotonic()
        self.assertEqual(process_manager.stop(self.paths, self.log, False, 15, interactive=False), 0)
        self.assertLess(time.monotonic() - t0, 5)            # 応答待ちで長く止まらない
        self.assertTrue(pid_alive(other.pid))
        self.assertIsNone(read_instance_info(self.paths))

    def test_start_with_record_of_reused_pid(self):
        """再起動後に残った記録（別のプログラムが同じ PID）でも、普通に起動できる。"""
        from app_core.winapi import process_start_time
        other = self.sleeper()
        write_instance_info(self.paths, {"pid": other.pid, "url": "http://127.0.0.1:1/", "instance_id": "old",
                                         "state": "ready", "pid_start": process_start_time(other.pid) - 3600})
        url = self.ensure()
        self.assertIsNotNone(probe_health(url))
        self.assertTrue(pid_alive(other.pid))
        self.assertNotEqual(read_instance_info(self.paths)["pid"], other.pid)

    def test_start_replaces_hung_previous_server(self):
        """前回のサーバーが本当に残っていて応答しない → 5 秒で終わらせて起動し直す。"""
        import signal
        url = self.ensure()
        old = read_instance_info(self.paths)
        self.assertIsInstance(old.get("pid_start"), float)
        os.kill(old["pid"], signal.SIGSTOP)                   # 固まった状態
        t0 = time.monotonic()
        url2 = self.ensure()
        self.assertLess(time.monotonic() - t0, 20)
        self.assertFalse(pid_alive(old["pid"]))
        new = read_instance_info(self.paths)
        self.assertNotEqual(new["pid"], old["pid"])
        self.assertEqual(probe_health(url2)["instance_id"], new["instance_id"])


class AutoExitProcessTest(unittest.TestCase):
    """自動終了と、バックグラウンド中の自動終了抑制（実プロセス）。"""

    def start(self):
        self.port = free_port()
        self.env = TempEnv(app={"port": self.port, "startup_timeout_sec": 30, "monitor": {
            "heartbeat_interval_sec": 1, "foreground_timeout_sec": 2, "background_timeout_sec": 0,
            "auto_exit_enabled": True, "auto_exit_idle_minutes": 0.05, "resume_grace_sec": 1,
            "sleep_gap_threshold_sec": 30, "watchdog_interval_sec": 0.2, "lost_client_retention_sec": 60}}).__enter__()
        cfg = load_app_config()
        self.paths = RuntimePaths(cfg.app_id).ensure()
        from launch_guard import ensure_server

        self.url = ensure_server(cfg, self.paths, LaunchStatus(None, "", ""), null_logger("auto"))
        self.pid = read_instance_info(self.paths)["pid"]

    def tearDown(self):
        import process_manager

        process_manager.stop(self.paths, null_logger("x"), True, 5, interactive=False)
        self.env.__exit__(None, None, None)

    def wait_exit(self, seconds):
        deadline = time.time() + seconds
        while time.time() < deadline:
            if not pid_alive(self.pid):
                return True
            time.sleep(0.2)
        return False

    def test_exits_when_no_browser(self):
        self.start()
        self.assertTrue(self.wait_exit(15))
        log = read_logs(self.paths.logs, "サーバー")
        self.assertIn("自動終了", log)

    def test_background_client_keeps_server_alive(self):
        self.start()
        api = self.url.rstrip("/")
        http_json(api + "/api/client/register", {"client_id": "bg1", "visibility": "visible"})
        http_json(api + "/api/client/signal", {"client_id": "bg1", "event": "background"})
        # 心拍を送らずに、自動終了時間（3秒）とフォアグラウンド失効（2秒）を大きく超えて待つ
        self.assertFalse(self.wait_exit(8))
        _, st = http_json(api + "/api/status", timeout=3)
        self.assertEqual(st["monitor_status"]["suppress"], ["background_client"])
        # ブラウザーを閉じると（closed）自動終了する
        http_json(api + "/api/client/signal", {"client_id": "bg1", "event": "closed"})
        self.assertTrue(self.wait_exit(15))


if __name__ == "__main__":
    unittest.main()
