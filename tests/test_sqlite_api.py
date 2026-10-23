"""SQLite を読む設定でのサーバー結合テスト（複数 PC で使う場面）。"""
import json
import shutil
import sqlite3
import tempfile
from pathlib import Path

from tests.helpers import make_sample_sqlite
from tests.test_api import ServerTestBase

TABLE = "コイル包装仕様マスタ"


class SqliteApiTest(ServerTestBase):
    @classmethod
    def setUpClass(cls):
        cls.dbdir = Path(tempfile.mkdtemp(prefix="coil_sqlite_api_"))
        cls.db = make_sample_sqlite(cls.dbdir / "梱包資材マスタ.sqlite3")
        cls.ENV = {"data_source": "sqlite",
                   "coilmaster": {"db_folder": str(cls.dbdir) + "/", "db_file": cls.db.name,
                                  "data_cache_minutes": 10}}
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(cls.dbdir, ignore_errors=True)

    def config_path(self):
        from app_core.config import config_dir
        return config_dir() / "coilmaster.json"

    def edit_config_as_other_pc(self, **changes):
        p = self.config_path()
        data = json.loads(p.read_text(encoding="utf-8"))
        data.update(changes)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def write_db(self, sql):
        con = sqlite3.connect(str(self.db))
        con.execute(sql)
        con.commit()
        con.close()

    def open(self, refresh=False):
        st, s, _ = self.req("POST", "/api/coilmaster/open", {"refresh": refresh})
        self.assertEqual(st, 200)
        return s

    def test_open_reads_sqlite(self):
        s = self.open(True)
        self.assertEqual(s["messages"], [])
        self.assertEqual(s["data_info"]["label"], "SQLite")
        self.assertEqual(s["data_info"]["journal_mode"], "delete")
        self.assertGreater(s["total"], 0)
        self.assertEqual(s["freshness_check_sec"], 60)

    def test_freshness_detects_update_by_other_pc_and_open_rereads(self):
        s = self.open(True)
        fid = s["form_id"]
        st, f, _ = self.req("GET", "/api/coilmaster/%s/freshness" % fid)
        self.assertEqual((st, f["master_changed"], f["date_changed"], f["settings_changed"]), (200, False, False, False))
        self.write_db('UPDATE "%s" SET "用途名" = \'他PCで更新\' WHERE "包装仕様書№" = \'7C1167\'' % TABLE)
        st, f, _ = self.req("GET", "/api/coilmaster/%s/freshness" % fid)
        self.assertTrue(f["master_changed"])
        s2 = self.open(False)   # ［最新に更新］でなくても、更新されていれば一時保存を使わない
        self.assertIn("他PCで更新", [r[1] for r in s2["lb1"]])
        st, f, _ = self.req("GET", "/api/coilmaster/%s/freshness" % s2["form_id"])
        self.assertFalse(f["master_changed"])

    def test_settings_changed_on_other_pc_are_picked_up(self):
        s = self.open(True)
        p = self.config_path()
        original = json.loads(p.read_text(encoding="utf-8"))["filter_nos"]
        try:
            self.edit_config_as_other_pc(filter_nos="7c1167,2c0106")
            st, f, _ = self.req("GET", "/api/coilmaster/%s/freshness" % s["form_id"])
            self.assertTrue(f["settings_changed"])
            s2 = self.open(False)
            self.assertEqual([x[1] for x in s2["lb2"]], ["7C1167", "2C0106"])
            # 書きかけ（壊れた JSON）のときは前の設定のまま動く
            p.write_text("{ 書きかけ", encoding="utf-8")
            s3 = self.open(False)
            self.assertEqual([x[1] for x in s3["lb2"]], ["7C1167", "2C0106"])
        finally:
            data = json.loads(json.dumps(original))
            self.edit_config_as_other_pc_safe(filter_nos=data)

    def edit_config_as_other_pc_safe(self, **changes):
        p = self.config_path()
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            from tests.helpers import ROOT
            data = json.loads((ROOT / "config" / "coilmaster.json").read_text(encoding="utf-8"))
            data.update(self.ENV["coilmaster"], data_source="sqlite")
        data.update(changes)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def test_conflicting_saves_are_rejected(self):
        st, a, _ = self.req("GET", "/api/maintenance/filter-nos")        # A さんが画面を開く
        st, b, _ = self.req("GET", "/api/maintenance/filter-nos")        # B さんも開く
        try:
            st, r, _ = self.req("POST", "/api/maintenance/filter-nos",
                                {"text": "7c1167", "before": {"filter_nos": a["raw"]}})
            self.assertEqual(st, 200)                                    # A さんが保存
            st, r, _ = self.req("POST", "/api/maintenance/filter-nos",
                                {"text": "2c0106", "before": {"filter_nos": b["raw"]}})
            self.assertEqual((st, r["code"]), (409, "config_conflict"))  # B さんは上書きしない
            saved = json.loads(self.config_path().read_text(encoding="utf-8"))
            self.assertEqual(saved["filter_nos"], "7c1167")
            # 別の項目（データの場所）の保存は、№の一覧が変わっていても保存できる
            st, p, _ = self.req("GET", "/api/maintenance/db-path")
            st, r, _ = self.req("POST", "/api/maintenance/db-path",
                                {"db_folder": p["db_folder"], "db_file": p["db_file"],
                                 "before": {"db_folder": p["db_folder"], "db_file": p["db_file"]}})
            self.assertEqual(st, 200)
            self.assertFalse(self.config_path().with_name("coilmaster.json.lock").exists())
        finally:
            self.req("POST", "/api/maintenance/filter-nos", {"text": a["raw"]})

    def test_db_path_extension_depends_on_source(self):
        st, p, _ = self.req("GET", "/api/maintenance/db-path")
        self.assertEqual((p["label"], p["extensions"]), ("SQLite", [".sqlite3", ".sqlite", ".db"]))
        st, r, _ = self.req("POST", "/api/maintenance/db-path/test", {"db_folder": "C:\\x", "db_file": "a.accdb"})
        self.assertEqual(st, 400)
        st, r, _ = self.req("POST", "/api/maintenance/db-path/test",
                            {"db_folder": str(self.dbdir) + "/", "db_file": self.db.name})
        self.assertEqual((st, r["connected"]), (200, True))

    def test_read_error_message_when_db_missing(self):
        try:
            self.edit_config_as_other_pc(db_file="無い.sqlite3")
            s = self.open(True)
            self.assertEqual(s["messages"][0]["title"], "データを読み込めません")
            self.assertIn("包装仕様マスタ（SQLite）", s["messages"][0]["text"])
            self.assertNotIn("Err=-1", s["messages"][0]["text"])
        finally:
            self.edit_config_as_other_pc(db_file=self.db.name)
