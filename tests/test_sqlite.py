"""SQLite（.sqlite3）読込のテスト。

共有フォルダー上の SQLite を複数 PC で使う前提で、
読み取り専用・接続を持ち続けない・書き込み中の待ち／やり直し・読込中の一貫性・
更新の検知（古いデータを使い続けない）を確かめる。
"""
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path

from tests.helpers import (FakeSettings, capture_logger, engine, make_sample_sqlite, null_logger,
                           sample_reader)

from app.repositories.access_repository import AccessReadError, CachedReader
from app.repositories.sqlite_repository import (SqliteTableReader, file_signature, sqlite_uri, to_text)
from app.services.coilmaster_service import CoilMasterForm

TABLE = "コイル包装仕様マスタ"


def reader(timeout=0.2, retries=2, wait=0.1, log=None):
    return SqliteTableReader(timeout, retries, log or null_logger(), wait)


class SqliteTestBase(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="coil_sqlite_"))
        self.db = make_sample_sqlite(self.dir / "梱包資材マスタ.sqlite3")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, sql, *args):
        con = sqlite3.connect(str(self.db))
        try:
            con.execute(sql, args)
            con.commit()
        finally:
            con.close()


class ReadTest(SqliteTestBase):
    def test_same_content_as_sample(self):
        want = sample_reader().read_table("", TABLE)
        got = reader().read_table(str(self.db), TABLE)
        self.assertEqual(got.field_names, want.field_names)
        self.assertEqual(got.rows, want.rows)
        self.assertEqual(got.extra["journal_mode"], "delete")
        self.assertEqual(got.warnings, [])

    def test_form_results_same_as_sample(self):
        """画面の結果（並び順・右の一覧・詳細）が、従来のデータで読んだときと同じ。"""
        def run(rd, db_folder, db_file):
            fs = FakeSettings()
            fs.db_folder, fs.db_file = db_folder, db_file
            f = CoilMasterForm(fs, rd, engine(instr_mode="nls_find"), null_logger())
            f.initialize()
            out = [[r.columns for r in f.lb1], [r.columns for r in f.lb2], f.lb2_missing]
            for i in range(len(f.lb2)):
                f.on_list_change("2", i)
                out.append(dict(f.captions))
            f.filter_lb1("russia")
            out.append([r.columns for r in f.lb1])
            return out
        a = run(sample_reader(), "", "")
        b = run(reader(), str(self.dir) + os.sep, self.db.name)
        self.assertEqual(a, b)

    def test_read_only_and_no_handle_left(self):
        before = self.db.read_bytes()
        sig = file_signature(str(self.db))
        reader().read_table(str(self.db), TABLE)
        self.assertEqual(self.db.read_bytes(), before)          # 何も書き込まない
        self.assertEqual(file_signature(str(self.db)), sig)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), [self.db.name])   # -journal などを作らない
        if os.path.isdir("/proc/self/fd"):                      # ファイルを開いたままにしない
            open_files = [os.path.realpath("/proc/self/fd/" + fd) for fd in os.listdir("/proc/self/fd")]
            self.assertNotIn(os.path.realpath(str(self.db)), open_files)
        # ロックも残らない: すぐに排他ロックで書き込める
        con = sqlite3.connect(str(self.db), timeout=0)
        con.execute("BEGIN EXCLUSIVE")
        con.rollback()
        con.close()

    def test_query_only_even_if_writable(self):
        """読込の接続では、誤って書き込む SQL を実行できない（mode=ro と query_only）。"""
        rd = reader()
        con = sqlite3.connect(sqlite_uri(str(self.db)), uri=True)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                con.execute('DELETE FROM "%s"' % TABLE)
        finally:
            con.close()
        self.assertEqual(len(rd.read_table(str(self.db), TABLE).rows), len(sample_reader().read_table("", TABLE).rows))

    def test_path_with_special_characters(self):
        sub = self.dir / "【■】_参照用 #1 ?x %20"
        try:
            sub.mkdir()
        except OSError:
            self.skipTest("この OS ではフォルダー名に使えない文字があります")
        db = make_sample_sqlite(sub / "梱包資材マスタ.sqlite3")
        t = reader().read_table(str(db), TABLE)
        self.assertGreater(len(t.rows), 0)

    def test_uri_for_unc_and_drive(self):
        import ntpath
        import app.repositories.sqlite_repository as m
        old = m.os.path
        m.os.path = ntpath
        try:
            self.assertTrue(m.sqlite_uri(r"\\srv\share\a.sqlite3").startswith("file:////srv/share/a.sqlite3"))
            self.assertEqual(m.sqlite_uri(r"C:\d\a b#.sqlite3"), "file:///C:/d/a%20b%23.sqlite3?mode=ro")
        finally:
            m.os.path = old

    def test_errors_are_explained(self):
        rd = reader()
        with self.assertRaises(AccessReadError) as cm:
            rd.read_table(str(self.dir / "無い.sqlite3"), TABLE)
        self.assertIn("見つかりません", cm.exception.description)
        with self.assertRaises(AccessReadError) as cm:
            rd.read_table(str(self.db), "無いテーブル")
        self.assertIn("テーブル「無いテーブル」がありません", cm.exception.description)
        bad = self.dir / "bad.sqlite3"
        bad.write_bytes(b"this is not a database" * 100)
        with self.assertRaises(AccessReadError) as cm:
            rd.read_table(str(bad), TABLE)
        self.assertIn("SQLite のデータベースとして読めません", cm.exception.description)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), sorted([self.db.name, bad.name]))

    def test_hot_journal_message(self):
        (self.dir / (self.db.name + "-journal")).write_bytes(b"x")
        exc = reader()._translate(sqlite3.OperationalError("attempt to write a readonly database"), TABLE,
                                  str(self.db))
        self.assertIn("書き込み途中で止まった跡", exc.description)

    def test_wal_mode_warning(self):
        db = make_sample_sqlite(self.dir / "wal.sqlite3", journal_mode="wal")
        t = reader().read_table(str(db), TABLE)
        self.assertEqual(t.extra["journal_mode"], "wal")
        self.assertTrue(any("WAL" in w for w in t.warnings))


class ValueConversionTest(unittest.TestCase):
    def test_to_text(self):
        self.assertEqual(to_text(None, False), (None, True))
        self.assertEqual(to_text("ＥＸＰＳパレット：", False), ("ＥＸＰＳパレット：", True))   # 全角はそのまま
        self.assertEqual(to_text(12, False), ("12", True))
        self.assertEqual(to_text(3.0, False), ("3", True))
        self.assertEqual(to_text(2.5, False), ("2.5", True))
        self.assertEqual(to_text(b"\x00\x01", False), ("", False))
        # 日付の列だけ、ISO 形式を Access（CStr）と同じ表記にする
        self.assertEqual(to_text("2024-01-05 09:07:03", True), ("2024/01/05 9:07:03", True))
        self.assertEqual(to_text("2024-01-05", True), ("2024/01/05", True))
        self.assertEqual(to_text("2024-01-05 00:00:00", True), ("2024/01/05", True))
        self.assertEqual(to_text("2014/11/18 14:09:34", True), ("2014/11/18 14:09:34", True))   # 実データの形式
        self.assertEqual(to_text("2024-01-05", False), ("2024-01-05", True))   # 日付の列以外は変えない

    def test_typed_columns(self):
        d = Path(tempfile.mkdtemp(prefix="coil_sqlite_"))
        try:
            db = d / "t.sqlite3"
            con = sqlite3.connect(str(db))
            con.execute('CREATE TABLE t (a INTEGER, b REAL, c TEXT, 更新日付 DATETIME, e BLOB)')
            con.execute("INSERT INTO t VALUES (1, 1.5, NULL, '2023-04-01 13:05:00', x'00ff')")
            con.commit()
            con.close()
            t = reader().read_table(str(db), "t")
            self.assertEqual(t.rows, [["1", "1.5", None, "2023/04/01 13:05:00", ""]])
            self.assertTrue(any("フィールド[e]" in w for w in t.warnings))
        finally:
            shutil.rmtree(d, ignore_errors=True)


class ConcurrencyTest(SqliteTestBase):
    """他の PC が書き込んでいるときの動き。"""

    def hold_lock(self, mode, seconds, started, sql=None):
        con = sqlite3.connect(str(self.db), timeout=5, isolation_level=None, check_same_thread=False)
        con.execute("BEGIN " + mode)
        if sql:
            con.execute(sql)
        started.set()
        time.sleep(seconds)
        con.execute("COMMIT")
        con.close()

    def test_waits_and_retries_while_writer_holds_exclusive_lock(self):
        log, h = capture_logger("sqlite-retry")
        started = threading.Event()
        th = threading.Thread(target=self.hold_lock, args=("EXCLUSIVE", 0.8, started))
        th.start()
        started.wait(5)
        t = reader(timeout=0.1, retries=5, wait=0.2, log=log).read_table(str(self.db), TABLE)
        th.join()
        self.assertGreater(len(t.rows), 0)
        self.assertTrue(any("書き込み中のため" in line for line in h.lines))

    def test_gives_clear_message_when_lock_persists(self):
        started = threading.Event()
        th = threading.Thread(target=self.hold_lock, args=("EXCLUSIVE", 1.5, started))
        th.start()
        started.wait(5)
        try:
            with self.assertRaises(AccessReadError) as cm:
                reader(timeout=0.05, retries=1, wait=0.05).read_table(str(self.db), TABLE)
            self.assertIn("他の PC が書き込み中", cm.exception.description)
            self.assertIn("最新に更新", cm.exception.description)
        finally:
            th.join()

    def test_reads_committed_data_while_other_pc_is_writing(self):
        """書き込み途中（未確定）の内容は見えず、確定済みの内容を一貫して読める。"""
        first = reader().read_table(str(self.db), TABLE)
        started = threading.Event()
        sql = 'UPDATE "%s" SET "納入先名" = \'書き込み途中\'' % TABLE
        th = threading.Thread(target=self.hold_lock, args=("IMMEDIATE", 0.5, started, sql))
        th.start()
        started.wait(5)
        during = reader().read_table(str(self.db), TABLE)
        th.join()
        self.assertEqual(during.rows, first.rows)
        after = reader().read_table(str(self.db), TABLE)
        self.assertTrue(all(r[first.field_names.index("納入先名")] == "書き込み途中" for r in after.rows))

    def test_writer_is_not_blocked_by_reader_after_read(self):
        """読み終えたらロックを放すので、他の PC の書き込みを待たせない。"""
        rd = reader()
        for _ in range(3):
            rd.read_table(str(self.db), TABLE)
            con = sqlite3.connect(str(self.db), timeout=0)
            con.execute('UPDATE "%s" SET "用途名" = "用途名"' % TABLE)
            con.commit()
            con.close()


class ChangeDetectionTest(SqliteTestBase):
    """古いデータを使い続けない（他の PC の更新・日付の変化）。"""

    def test_signature_changes_on_commit_even_if_size_same(self):
        self.write('UPDATE "%s" SET "用途名" = \'X\' WHERE rowid = 1' % TABLE)
        a = file_signature(str(self.db))
        os.utime(str(self.db), ns=(a[0], a[0]))
        self.write('UPDATE "%s" SET "用途名" = \'Y\' WHERE rowid = 1' % TABLE)   # 大きさが変わらない更新
        os.utime(str(self.db), ns=(a[0], a[0]))                   # 更新時刻の精度が粗い共有フォルダーを想定
        b = file_signature(str(self.db))
        self.assertEqual((a[0], a[1]), (b[0], b[1]))
        self.assertNotEqual(a, b)
        self.assertEqual(b[2], a[2] + 1)        # SQLite の変更カウンター（コミットごとに増える）

    def test_cache_rereads_when_master_updated(self):
        log, h = capture_logger("sqlite-cache")
        cr = CachedReader(reader(), 600, log)
        t1 = cr.read_table(str(self.db), TABLE)
        self.assertIs(cr.read_table(str(self.db), TABLE), t1)            # 変更なし → 一時保存を使う
        self.assertFalse(cr.is_changed(str(self.db), t1.signature))
        self.write('UPDATE "%s" SET "用途名" = \'変更後\' WHERE rowid = 1' % TABLE)
        self.assertTrue(cr.is_changed(str(self.db), t1.signature))
        t2 = cr.read_table(str(self.db), TABLE)                          # 保存期間内でも読み直す
        self.assertIsNot(t2, t1)
        self.assertIn("変更後", [r[t2.field_names.index("用途名")] for r in t2.rows])
        self.assertTrue(any("他の PC でマスタが更新されたため" in line for line in h.lines))

    def test_cache_rereads_when_date_changes(self):
        day = ["2026/10/22"]
        cr = CachedReader(reader(), 24 * 3600, null_logger(), today=lambda: day[0])
        t1 = cr.read_table(str(self.db), TABLE)
        self.assertIs(cr.read_table(str(self.db), TABLE), t1)
        day[0] = "2026/10/23"
        self.assertIsNot(cr.read_table(str(self.db), TABLE), t1)

    def test_is_changed_unknown_when_file_unreachable(self):
        cr = CachedReader(reader(), 600, null_logger())
        t = cr.read_table(str(self.db), TABLE)
        os.remove(str(self.db))
        self.assertIsNone(cr.is_changed(str(self.db), t.signature))


if __name__ == "__main__":
    unittest.main()


class DiagnoseTest(SqliteTestBase):
    def test_diagnose_sqlite(self):
        import contextlib
        import io

        import start_app
        from app.settings import CoilMasterSettings
        st = CoilMasterSettings("sqlite", str(self.dir) + os.sep, self.db.name, TABLE, "", "", "", Path("x"),
                                [], 1, "selected_row")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ok = start_app._diagnose_sqlite(st, null_logger())
        self.assertTrue(ok, out.getvalue())
        self.assertIn("SQLite 読込: OK", out.getvalue())
        self.assertIn("整合性（quick_check）: OK", out.getvalue())
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), [self.db.name])
