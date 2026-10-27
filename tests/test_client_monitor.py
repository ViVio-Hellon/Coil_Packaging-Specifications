"""接続監視（バックグラウンド・スリープ復帰・自動終了抑制）のテスト。時計は差し替えて検証する。"""
import unittest

from tests.helpers import null_logger

from app_core.client_monitor import STATE_ACTIVE, STATE_BACKGROUND, STATE_LOST, ClientMonitor
from app_core.config import MonitorConfig
from app_core.jobs import JobTracker


class Clock:
    def __init__(self):
        self.wall = 1_700_000_000.0
        self.mono = 1000.0

    def advance(self, sec, wall_extra=0.0, mono_extra=0.0):
        self.wall += sec + wall_extra
        self.mono += sec + mono_extra


class MonitorTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.cfg = MonitorConfig(heartbeat_interval_sec=15, foreground_timeout_sec=120, background_timeout_sec=0,
                                 auto_exit_enabled=True, auto_exit_idle_minutes=30, resume_grace_sec=300,
                                 sleep_gap_threshold_sec=30, watchdog_interval_sec=5)
        self.jobs = JobTracker()
        self.exits = []
        self.mon = ClientMonitor(self.cfg, self.jobs, null_logger("mon"), on_auto_exit=self.exits.append,
                                 clock_wall=lambda: self.clock.wall, clock_mono=lambda: self.clock.mono)

    def run_for(self, seconds, step=5):
        """監視ループを step 秒ごとに回す（時計は通常どおり進む）。"""
        last = None
        t = 0
        while t < seconds:
            self.clock.advance(step)
            t += step
            last = self.mon.tick()
        return last

    def state_of(self, cid):
        return {c["client_id"]: c["state"] for c in self.mon.status()["clients"]}.get(cid)

    def test_foreground_client_lost_after_timeout(self):
        self.mon.register("c1", "/", "visible")
        self.mon.tick()
        self.run_for(115)
        self.assertEqual(self.state_of("c1"), STATE_ACTIVE)
        self.run_for(10)
        self.assertEqual(self.state_of("c1"), STATE_LOST)

    def test_heartbeat_keeps_active(self):
        self.mon.register("c1", "/", "visible")
        for _ in range(20):
            self.run_for(15)
            self.mon.heartbeat("c1", "visible")
        self.assertEqual(self.state_of("c1"), STATE_ACTIVE)

    def test_background_client_never_lost_and_blocks_exit(self):
        """バックグラウンドで心拍が止まっても停止しない。"""
        self.mon.register("c1", "/", "visible")
        self.mon.signal("c1", "background")
        self.mon.tick()
        decision = self.run_for(6 * 3600)      # 6 時間 心拍なし
        self.assertEqual(self.state_of("c1"), STATE_BACKGROUND)
        self.assertFalse(decision["should_exit"])
        self.assertEqual(decision["suppress"], ["background_client"])
        self.assertEqual(self.exits, [])

    def test_background_timeout_option(self):
        self.mon.cfg.background_timeout_sec = 600
        self.mon.register("c1", "/", "hidden")
        self.mon.tick()
        self.run_for(605)
        self.assertEqual(self.state_of("c1"), STATE_LOST)

    def test_hidden_heartbeat_marks_background(self):
        self.mon.register("c1", "/", "visible")
        self.mon.heartbeat("c1", "hidden")
        self.assertEqual(self.state_of("c1"), STATE_BACKGROUND)
        self.mon.signal("c1", "foreground")
        self.assertEqual(self.state_of("c1"), STATE_ACTIVE)

    def test_auto_exit_after_idle(self):
        self.mon.register("c1", "/", "visible")
        self.mon.tick()
        self.mon.signal("c1", "closed")
        d = self.run_for(29 * 60)
        self.assertFalse(d["should_exit"])
        d = self.run_for(60 + 5)
        self.assertTrue(d["should_exit"] or self.exits)
        self.assertEqual(len(self.exits), 1)
        self.run_for(120)
        self.assertEqual(len(self.exits), 1)             # 1 回だけ

    def test_jobs_block_exit(self):
        self.mon.tick()
        with self.jobs.track("長い処理"):
            d = self.run_for(40 * 60)
            self.assertFalse(d["should_exit"])
            self.assertEqual(d["suppress"], ["jobs_running"])
        self.assertEqual(self.exits, [])

    def test_auto_exit_disabled(self):
        self.mon.cfg.auto_exit_enabled = False
        self.mon.tick()
        self.run_for(3 * 3600)
        self.assertEqual(self.exits, [])

    def test_server_side_sleep_detection_gives_grace(self):
        """サーバー自身がスリープしていた（監視ループの時刻が飛んだ）場合は失効させない。"""
        self.mon.register("c1", "/", "visible")
        self.mon.tick()
        self.clock.advance(3600)                         # 1 時間スリープ
        d = self.mon.tick()
        self.assertTrue(d["sleep_detected"])
        self.assertIn("resume_grace", d["suppress"])
        self.assertEqual(self.state_of("c1"), STATE_ACTIVE)
        self.run_for(200)
        self.assertEqual(self.state_of("c1"), STATE_ACTIVE)   # 猶予中は失効させない
        self.mon.heartbeat("c1", "visible")                   # ブラウザーが再接続
        self.run_for(100)
        self.assertEqual(self.state_of("c1"), STATE_ACTIVE)

    def test_sleep_with_only_wall_clock_jump(self):
        self.mon.tick()
        self.clock.advance(5, wall_extra=900)            # 壁時計だけ進む（OS によって単調時計が止まる）
        self.assertTrue(self.mon.tick()["sleep_detected"])

    def test_sleep_resets_idle_timer(self):
        self.mon.tick()
        self.run_for(25 * 60)
        self.clock.advance(4 * 3600)
        d = self.mon.tick()
        self.assertTrue(d["sleep_detected"])
        self.assertFalse(d["should_exit"])
        d = self.run_for(10 * 60)
        self.assertFalse(d["should_exit"])
        self.assertEqual(self.exits, [])

    def test_large_tick_gap_counts_as_sleep(self):
        self.mon.tick()
        self.clock.advance(60)                           # 監視間隔 5 秒に対して 60 秒の空白
        self.assertTrue(self.mon.tick()["sleep_detected"])

    def test_client_resume_signal_revives_lost(self):
        self.mon.register("c1", "/", "visible")
        self.mon.tick()
        self.run_for(200)
        self.assertEqual(self.state_of("c1"), STATE_LOST)
        self.mon.signal("c1", "sleep-resume", detail={"gap_ms": 600000})
        self.assertEqual(self.state_of("c1"), STATE_ACTIVE)
        self.assertGreater(self.mon.status()["grace_remaining_sec"], 0)

    def test_resume_while_hidden_stays_background(self):
        """凍結タブの再開（まだ非表示）で active にすると、心拍間引きで失効しうるため background のまま。"""
        self.mon.register("c1", "/", "visible")
        self.mon.signal("c1", "background", visibility="hidden")
        self.mon.signal("c1", "resume", visibility="hidden")
        self.assertEqual(self.state_of("c1"), STATE_BACKGROUND)
        self.assertGreater(self.mon.status()["grace_remaining_sec"], 0)
        self.mon.tick()
        self.run_for(3600)
        self.assertEqual(self.state_of("c1"), STATE_BACKGROUND)

    def test_unknown_client_heartbeat_registers(self):
        r = self.mon.heartbeat("new", "visible")
        self.assertTrue(r["registered"])
        self.assertEqual(self.state_of("new"), STATE_ACTIVE)

    def test_lost_client_pruned_after_retention_and_hold(self):
        self.mon.cfg.lost_client_retention_sec = 600
        self.mon.cfg.silent_client_hold_sec = 1800
        self.mon.register("c1", "/", "visible")
        self.mon.tick()
        self.run_for(200)
        self.assertEqual(self.state_of("c1"), STATE_LOST)
        self.run_for(900)
        self.assertEqual(self.state_of("c1"), STATE_LOST)     # 保持期限内は残す
        self.run_for(1000)
        self.assertIsNone(self.state_of("c1"))

    # ------------------------------------------------------------------ 途絶した画面（閉じた合図なし）
    def test_silent_visible_client_blocks_exit_until_hold(self):
        """表示中のまま心拍が途絶えた画面は、閉じた合図が無い限り保持期限まで自動終了させない。"""
        self.mon.register("c1", "/", "visible")
        self.mon.tick()
        d = self.run_for(3 * 3600)
        self.assertEqual(self.state_of("c1"), STATE_LOST)
        self.assertEqual(self.exits, [])
        self.assertIn("silent_client", d["suppress"])
        self.assertEqual((d["present"], d["silent"]), (0, 1))
        st = self.mon.status()
        self.assertEqual((st["silent"], st["silent_client_hold_sec"]), (1, 43200))
        self.assertIn("silent_client", st["suppress"])
        # 保持期限（12 時間）を過ぎたら閉じたものとみなし、そこから 30 分で終了
        self.run_for(12 * 3600 - 3 * 3600 + 25 * 60)
        self.assertEqual(self.exits, [])
        self.run_for(10 * 60)
        self.assertEqual(len(self.exits), 1)

    def test_hold_zero_restores_previous_behavior(self):
        self.mon.cfg.silent_client_hold_sec = 0
        self.mon.register("c1", "/", "visible")
        self.mon.tick()
        self.run_for(30 * 60 + 300)
        self.assertEqual(len(self.exits), 1)

    def test_closed_tab_still_exits_after_idle(self):
        """閉じた合図（pagehide）が来た画面は保持しない。従来どおり 30 分で終了。"""
        self.mon.register("c1", "/", "visible")
        self.mon.tick()
        self.mon.signal("c1", "closed")
        self.run_for(29 * 60)
        self.assertEqual(self.exits, [])
        self.run_for(2 * 60)
        self.assertEqual(len(self.exits), 1)

    def test_browser_resumes_long_after_server(self):
        """スリープ復帰でサーバーだけ先に戻り、ブラウザーが 40 分遅れて戻る（調査で誤終了した例）。"""
        self.mon.register("c1", "/", "visible")
        self.mon.tick()
        self.clock.advance(8 * 3600)
        self.assertTrue(self.mon.tick()["sleep_detected"])
        self.run_for(40 * 60)
        self.assertEqual(self.exits, [])
        self.mon.signal("c1", "sleep-resume", "visible", detail={"gap_ms": 9 * 3600 * 1000})
        self.mon.heartbeat("c1", "visible")
        self.assertEqual(self.state_of("c1"), STATE_ACTIVE)
        for _ in range(240):
            self.run_for(15)
            self.mon.heartbeat("c1", "visible")
        self.assertEqual(self.exits, [])

    def test_hidden_signal_lost_then_frozen(self):
        """非表示の合図が届かないまま凍結（サーバーからは表示中のまま途絶）でも終了しない。"""
        self.mon.register("c1", "/", "visible")
        self.mon.tick()
        self.run_for(5 * 3600)
        self.assertEqual(self.exits, [])
        self.mon.signal("c1", "resume", "hidden")                # 凍結から再開（まだ非表示）
        self.assertEqual(self.state_of("c1"), STATE_BACKGROUND)

    def test_browser_only_stopped_then_back(self):
        """ブラウザーだけ止まり（サーバーは動作）、40 分後に戻る。戻ったら保持は解除。"""
        self.mon.register("c1", "/", "visible")
        self.mon.tick()
        self.run_for(40 * 60)
        self.assertEqual(self.exits, [])
        self.mon.heartbeat("c1", "visible")
        d = self.mon.tick()
        self.assertEqual((self.state_of("c1"), d["silent"]), (STATE_ACTIVE, 0))
        self.assertNotIn("silent_client", d["suppress"])

    def test_hold_counts_from_last_lost(self):
        """一度戻ってからまた途絶えた場合は、保持期限を数え直す。"""
        self.mon.cfg.silent_client_hold_sec = 3600
        self.mon.register("c1", "/", "visible")
        self.mon.tick()
        self.run_for(50 * 60)
        self.mon.heartbeat("c1", "visible")
        self.run_for(50 * 60)
        self.assertEqual(self.exits, [])
        self.assertIn("silent_client", self.mon.tick()["suppress"])

if __name__ == "__main__":
    unittest.main()
