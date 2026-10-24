"""ログの置き場所・名前の決まり（日報複合ツールに合わせる）のテスト。"""
import json
import logging
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from tests.helpers import TempEnv

from app_core.log_output import (LogDestination, LogOutput, StreamToLog, pc_name, read_text, safe_name)
from app_core.logging_setup import setup_logging

PC = "NLM-NGY-240638"
DAY = time.strftime("%Y%m%d")


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="coil_log_"))
        self.out = self.dir / "share"          # <ログの出力パス>
        self.out.mkdir()
        self.local = self.dir / "local" / "logs"   # %LOCALAPPDATA%\<アプリID>\logs
        self.addCleanup(shutil.rmtree, str(self.dir), True)   # 後に登録した close より後で消す

    def output(self, output_dir=None, **kw):
        o = LogOutput("coilspec", str(self.out) if output_dir is None else output_dir, self.local, "1.1.0",
                      pc=PC, **kw)
        self.addCleanup(o.close)
        return o

    def files(self, d):
        return sorted(p.name for p in Path(d).iterdir()) if Path(d).is_dir() else []


class NamingTest(Base):
    def test_names_and_place(self):
        o = self.output()
        logs = setup_logging(o, ["app", "server", "monitor", "launcher", "stop"])
        for lg in logs.values():
            lg.info("テスト")
        o.events.record("マスタ読込", True, rows=187)
        o.flush()
        self.assertEqual(self.files(self.out), ["coilspec"])            # 出力パスの直下には置かない
        self.assertEqual(self.files(self.out / "coilspec"), sorted([
            "coilspec_%s_%s.log" % (PC, DAY),
            "coilspec_サーバー_%s_%s.log" % (PC, DAY),
            "coilspec_接続監視_%s_%s.log" % (PC, DAY),
            "coilspec_起動_%s_%s.log" % (PC, DAY),
            "coilspec_停止_%s_%s.log" % (PC, DAY),
            "coilspec_記録_%s_%s.jsonl" % (PC, DAY),
        ]))
        self.assertFalse(self.local.exists() and any(self.local.iterdir()))   # ローカルには書かない
        rec = json.loads((self.out / "coilspec" / ("coilspec_記録_%s_%s.jsonl" % (PC, DAY))).read_text(encoding="utf-8"))
        self.assertEqual((rec["event"], rec["ok"], rec["tool"], rec["pc"], rec["detail"]["rows"]),
                         ("マスタ読込", True, "coilspec", PC, 187))
        for k in ("ts", "user", "version", "pid"):
            self.assertIn(k, rec)

    def test_every_name_starts_with_tool_id_and_has_pc(self):
        d = LogDestination("coilspec", "", self.local, pc=PC)
        for kind in ("", "記録", "サーバー出力"):
            name = d.file_name(kind, "log")
            self.assertTrue(name.startswith("coilspec_"))
            self.assertIn("_%s_" % PC, name)

    def test_tool_id_rule(self):
        for bad in ("CoilSpec", "coil-spec", "1coil", "", "コイル"):
            with self.assertRaises(ValueError):
                LogDestination(bad, "", self.local)
        LogDestination("coilspec2", "", self.local)

    def test_pc_name_is_safe(self):
        self.assertEqual(safe_name('PC:01/"A"', "x"), "PC-01-A")
        old = os.environ.get("COMPUTERNAME")
        os.environ["COMPUTERNAME"] = "NLM-NGY-240638"
        try:
            self.assertEqual(pc_name(), "NLM-NGY-240638")
        finally:
            if old is None:
                os.environ.pop("COMPUTERNAME", None)
            else:
                os.environ["COMPUTERNAME"] = old


class FallbackTest(Base):
    def test_unset_output_path_writes_local_in_same_form(self):
        o = self.output(output_dir="")
        setup_logging(o, ["app"])["app"].info("x")
        o.flush()
        self.assertEqual(self.files(self.local / "coilspec"), ["coilspec_%s_%s.log" % (PC, DAY)])
        self.assertEqual(o.status()["using"], "local")

    def test_unreachable_output_path_falls_back_and_is_not_created(self):
        missing = self.dir / "無い共有"
        o = self.output(output_dir=str(missing))
        setup_logging(o, ["app"])["app"].info("業務ログ")
        o.flush()
        self.assertFalse(missing.exists())                   # 出力パス自体は作らない
        text = (self.local / "coilspec" / ("coilspec_%s_%s.log" % (PC, DAY))).read_text(encoding="utf-8")
        self.assertIn("出力パスに書けないため、この端末のローカルに書きます", text)
        self.assertIn("業務ログ", text)
        self.assertIn("出力パスがありません", o.status()["last_error"])

    def test_returns_to_output_path_after_retry_interval(self):
        now = [1000.0]
        d = LogDestination("coilspec", str(self.out), self.local, retry_sec=60, pc=PC, clock=lambda: now[0])
        self.assertEqual(d.append("", "log", "a\n"), "shared")
        shutil.rmtree(str(self.out))                          # ネットワークが切れた想定
        self.assertEqual(d.append("", "log", "b\n"), "local")
        self.out.mkdir()                                      # 戻った
        self.assertEqual(d.append("", "log", "c\n"), "local")   # 再試行の間隔までは待つ
        now[0] += 61
        self.assertEqual(d.append("", "log", "d\n"), "shared")

    def test_logging_never_raises_when_nothing_is_writable(self):
        blocker = self.dir / "file_not_dir"
        blocker.write_text("x")
        d = LogDestination("coilspec", "", blocker, pc=PC)     # ローカルの場所がファイル → 書けない
        self.assertEqual(d.append("", "log", "x\n"), "")
        o = LogOutput("coilspec", "", blocker, pc=PC)
        setup_logging(o, ["app"])["app"].error("書けなくても止まらない")
        o.events.record("テスト")
        self.assertTrue(o.flush())
        o.close()

    def test_close_writes_rest_locally_when_output_path_hangs(self):
        o = LogOutput("coilspec", str(self.out), self.local, pc=PC)
        orig = o.dest.append

        def slow(*a, **k):
            time.sleep(1.0)
            return orig(*a, **k)
        o.dest.append = slow
        lg = setup_logging(o, ["app"])["app"]
        for i in range(5):
            lg.info("行%d", i)
        time.sleep(0.05)
        t0 = time.monotonic()
        o.close(timeout=0.2)
        self.assertLess(time.monotonic() - t0, 0.9)          # 待ち続けない
        local = self.local / "coilspec" / ("coilspec_%s_%s.log" % (PC, DAY))
        self.assertIn("行4", local.read_text(encoding="utf-8"))
        o.writer._thread.join(3)        # 遅い書き込みが終わってから片付ける


class OtherFilesTest(Base):
    def make(self, d, name, days_ago=0):
        p = Path(d) / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x\n", encoding="utf-8")
        t = time.time() - days_ago * 86400
        os.utime(str(p), (t, t))
        return p

    def old_day(self, days):
        return time.strftime("%Y%m%d", time.localtime(time.time() - days * 86400))

    def test_cleanup_only_own_tool_and_own_pc(self):
        tool = self.out / "coilspec"
        mine_old = self.make(tool, "coilspec_%s_%s.log" % (PC, self.old_day(100)))
        mine_old_rec = self.make(tool, "coilspec_記録_%s_%s.jsonl" % (PC, self.old_day(100)))
        mine_new = self.make(tool, "coilspec_%s_%s.log" % (PC, self.old_day(3)))
        other_pc = self.make(tool, "coilspec_%s_%s.log" % ("NLM-NGY-999999", self.old_day(100)))
        similar_pc = self.make(tool, "coilspec_%s_%s.log" % (PC + "0", self.old_day(100)))
        other_tool = self.make(self.out / "nippou", "nippou_動作記録_%s.log" % PC, 300)
        kanban = self.make(self.out / "kanban" / "記録" / "202601", "kanban_記録_%s_%s.jsonl" % (PC, self.old_day(300)), 300)
        local_old = self.make(self.local / "coilspec", "coilspec_サーバー_%s_%s.log" % (PC, self.old_day(100)))
        legacy = self.make(self.local, "app.log", 300)          # 前の場所・前の名前
        legacy_vbs = self.make(self.local, "launcher_vbs.log", 300)
        o = self.output(retention_days=90)
        removed = sorted(o.cleanup())
        self.assertEqual(removed, sorted(str(p) for p in (mine_old, mine_old_rec, local_old)))
        for p in (mine_new, other_pc, similar_pc, other_tool, kanban, legacy, legacy_vbs):
            self.assertTrue(p.exists(), p)

    def test_list_includes_legacy_but_not_other_tools(self):
        self.make(self.out / "coilspec", "coilspec_%s_%s.log" % (PC, DAY))
        self.make(self.out / "coilspec", "coilspec_%s_%s.log" % ("PC-B", DAY))
        self.make(self.local / "coilspec", "coilspec_%s_%s.log" % (PC, self.old_day(1)))
        self.make(self.out / "nippou", "nippou_起動_%s.log" % PC)
        self.make(self.out / "coilspec", "memo.txt")
        self.make(self.local, "app.log")
        self.make(self.local, "server.log.2")
        self.make(self.local, "other_tool.log")
        o = self.output()
        got = {(f["where"], f["name"], f["own_pc"]) for f in o.dest.list_files()}
        self.assertEqual(got, {
            ("shared", "coilspec_%s_%s.log" % (PC, DAY), True),
            ("shared", "coilspec_%s_%s.log" % ("PC-B", DAY), False),
            ("local", "coilspec_%s_%s.log" % (PC, self.old_day(1)), True),
            ("legacy", "app.log", True),
            ("legacy", "server.log.2", True),
        })

    def test_legacy_files_are_not_written_or_moved(self):
        legacy = self.make(self.local, "app.log")
        before = legacy.read_bytes()
        o = self.output()
        setup_logging(o, ["app"])["app"].info("新しい場所へ")
        o.flush()
        self.assertEqual(legacy.read_bytes(), before)


class ReadTest(Base):
    def test_read_utf16_legacy_vbs_log(self):
        p = self.dir / "launcher_vbs.log"
        p.write_bytes("2026/10/01 | 開始\r\n".encode("utf-16"))
        self.assertIn("開始", read_text(str(p)))

    def test_read_tail_only(self):
        p = self.dir / "big.log"
        p.write_text("".join("行%05d\n" % i for i in range(20000)), encoding="utf-8")
        text = read_text(str(p), max_bytes=1000)
        self.assertTrue(text.endswith("行19999\n"))
        self.assertNotIn("行00000", text)
        self.assertTrue(text.startswith("行"))                 # 途中から始まる行は捨てる

    def test_stream_to_log(self):
        o = self.output()
        s = StreamToLog(o.writer, label="stderr")
        s.write("Traceback (most recent call last):\n  File")
        s.write(' "x.py"\n')
        o.flush()
        text = (self.out / "coilspec" / ("coilspec_サーバー出力_%s_%s.log" % (PC, DAY))).read_text(encoding="utf-8")
        self.assertIn("stderr | Traceback", text)
        self.assertIn('stderr |   File "x.py"', text)


class ConfigTest(unittest.TestCase):
    def test_logging_config(self):
        from app_core.config import ConfigError, load_app_config
        with TempEnv(app={"logging": {"tool_id": "coilspec", "output_dir": "\\\\srv\\logs", "retention_days": 30}}):
            cfg = load_app_config()
            self.assertEqual((cfg.log_tool_id, cfg.log_output_dir, cfg.log_retention_days),
                             ("coilspec", "\\\\srv\\logs", 30))
        with TempEnv(app={"logging": {"tool_id": "CoilSpec"}}):
            with self.assertRaises(ConfigError):
                load_app_config()


if __name__ == "__main__":
    logging.basicConfig()
    unittest.main()
