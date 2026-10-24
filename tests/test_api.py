"""HTTP API の結合テスト（サーバーをテスト内で起動）。"""
import base64
import http.client
import json
import threading
import time
import unittest
from urllib.parse import quote
from pathlib import Path

from tests.helpers import TempEnv, read_logs

from app_core.client_monitor import ClientMonitor
from app_core.config import load_app_config
from app_core.context import CoreContext
from app_core.jobs import JobTracker
from app_core.logging_setup import setup_logging
from app_core.paths import RuntimePaths
from app_core.web import AppHTTPServer


class ServerTestBase(unittest.TestCase):
    """テスト内でサーバーを起動する共通部分。ENV に TempEnv の引数を指定する。"""

    ENV: dict = {}

    @classmethod
    def setUpClass(cls):
        cls.env = TempEnv(**cls.ENV).__enter__()
        from app import create_app

        cfg = load_app_config()
        paths = RuntimePaths(cfg.app_id).ensure()
        from app_core.log_output import create_log_output
        cls.output = create_log_output(cfg, paths)
        loggers = setup_logging(cls.output, ["server", "monitor", "app"])
        jobs = JobTracker()
        cls.shutdowns = []
        monitor = ClientMonitor(cfg.monitor, jobs, loggers["monitor"])
        cls.core = CoreContext(cfg, paths, loggers, jobs, monitor, "inst-1", "secret-token", cls.shutdowns.append,
                               log_output=cls.output, events=cls.output.events)
        web = create_app(cls.core)
        cls.core_web = web
        cls.httpd = AppHTTPServer(("127.0.0.1", 0), web)
        cls.port = cls.httpd.server_address[1]
        web.set_bound_port(cls.port)
        cls.core.port = cls.port
        cls.core.ready = True
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.output.close()
        cls.env.__exit__(None, None, None)

    def req(self, method, path, body=None, headers=None, raw=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs = {"Host": "127.0.0.1:%d" % self.port}
        if headers:
            hdrs.update(headers)
        data = raw
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=data, headers=hdrs)
        res = conn.getresponse()
        payload = res.read()
        conn.close()
        ctype = res.getheader("Content-Type", "")
        parsed = json.loads(payload.decode("utf-8")) if "json" in ctype and payload else payload
        return res.status, parsed, res

    def log_text(self, kind="", ext="log"):
        """書き込みスレッドを待ってから、このテストのログを読む。"""
        self.output.flush()
        return read_logs(self.core.paths.logs, kind, ext)

    def records(self):
        return [json.loads(x) for x in self.log_text("記録", "jsonl").splitlines()]


class ApiTest(ServerTestBase):
    # ------------------------------------------------------------------ 基盤
    def test_health(self):
        st, data, _ = self.req("GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertEqual((data["app_id"], data["instance_id"], data["ready"]), ("CoilPackagingSpec", "inst-1", True))
        self.assertIn("pid", data)

    def test_health_from_other_origin_is_minimal_with_cors(self):
        st, data, res = self.req("GET", "/api/health", headers={"Origin": "null"})
        self.assertEqual(st, 200)
        self.assertEqual(res.getheader("Access-Control-Allow-Origin"), "*")
        self.assertNotIn("pid", data)
        self.assertNotIn("app_root", data)

    def test_host_and_origin_checks(self):
        st, _, _ = self.req("GET", "/api/health", headers={"Host": "evil.example:80"})
        self.assertEqual(st, 403)
        st, _, _ = self.req("POST", "/api/coilmaster/open", {}, headers={"Origin": "http://evil.example"})
        self.assertEqual(st, 403)

    def test_pages_and_static(self):
        for path in ("/", "/maintenance", "/system"):
            st, body, res = self.req("GET", path)
            self.assertEqual(st, 200)
            self.assertIn(b"data-boot=", body)
        st, body, res = self.req("GET", "/static/js/coilmaster.js")
        self.assertEqual(st, 200)
        self.assertTrue(res.getheader("Content-Type").startswith("text/javascript"))
        st, _, _ = self.req("GET", "/static/../server.py")
        self.assertEqual(st, 404)
        st, _, _ = self.req("GET", "/static/%2e%2e/server.py")
        self.assertEqual(st, 404)

    def test_client_monitor_api(self):
        st, data, _ = self.req("POST", "/api/client/register", {"client_id": "abc", "visibility": "visible", "page": "/"})
        self.assertEqual((st, data["instance_id"]), (200, "inst-1"))
        st, data, _ = self.req("POST", "/api/client/heartbeat", {"client_id": "abc", "visibility": "visible"})
        self.assertEqual(data["client_state"], "active")
        # sendBeacon は text/plain で送られる
        st, data, _ = self.req("POST", "/api/client/signal", raw=json.dumps({"client_id": "abc", "event": "background"}).encode(),
                               headers={"Content-Type": "text/plain"})
        self.assertEqual((st, data["client_state"]), (200, "background"))
        st, data, _ = self.req("GET", "/api/status")
        self.assertIn("background_client", data["monitor_status"]["suppress"])
        st, data, _ = self.req("POST", "/api/client/signal", {"client_id": "abc", "event": "closed"})
        self.assertEqual(st, 200)
        st, _, _ = self.req("POST", "/api/client/heartbeat", {"visibility": "visible"})
        self.assertEqual(st, 400)

    def test_shutdown_requires_token(self):
        st, _, _ = self.req("POST", "/api/shutdown", {"token": "wrong"})
        self.assertEqual(st, 403)
        st, _, _ = self.req("POST", "/api/shutdown", {"confirm": True})          # Origin なし → 不可
        self.assertEqual(st, 403)
        st, data, _ = self.req("POST", "/api/shutdown", {"token": "secret-token", "reason": "test"})
        self.assertEqual(st, 200)
        self.assertEqual(self.shutdowns[-1], "test")

    # ------------------------------------------------------------------ 包装仕様表示
    def test_coilmaster_flow(self):
        st, s, _ = self.req("POST", "/api/coilmaster/open", {})
        self.assertEqual(st, 200)
        fid = s["form_id"]
        self.assertEqual(s["messages"], [])
        self.assertEqual(s["lb1"][0], ["EVERWIN", "ｺｳｷｮｳﾄﾞｷｮｳﾀｲ", "ｽｷｯﾄﾞ", "2C1225"])
        self.assertEqual(s["lb2"][3], ["ﾁﾕｳｺﾞｸ", "7C0103"])
        self.assertEqual([sec["section"] for sec in s["layout"]], ["指導書", "外装", "内装", "管理情報"])
        self.assertIn("8c0102", s["lb2_missing"])
        self.assertIsNone(s["summary"])

        st, r, _ = self.req("POST", "/api/coilmaster/%s/select" % fid, {"lb": "2", "index": 3})
        self.assertEqual((st, r["changed"]), (200, True))
        self.assertEqual(r["captions"]["lbl_v_url"], "7C0103")
        self.assertEqual(r["summary"], {"nyu": "ﾁﾕｳｺﾞｸ", "yoto": "ｹﾞﾝｻﾞｲ", "kubun": "輸出", "no": "7C0103"})
        st, r, _ = self.req("POST", "/api/coilmaster/%s/select" % fid, {"lb": "2", "index": 3})
        self.assertFalse(r["changed"])                                      # 同じ行は Change なし

        st, r, _ = self.req("POST", "/api/coilmaster/%s/filter" % fid, {"keyword": " russia "})
        self.assertEqual(r["lb1"], [["RUSSIA", "ｼﾞｸｳｹｳﾗ", "簡易輸出", "7C1167"]])
        st, r2, _ = self.req("POST", "/api/coilmaster/%s/filter" % fid, {"keyword": "7c116"})   # №でも検索できる
        self.assertEqual([x[3] for x in r2["lb1"]], ["7C1167"])
        st, r, _ = self.req("POST", "/api/coilmaster/%s/filter" % fid, {"keyword": "russia"})
        st, r, _ = self.req("POST", "/api/coilmaster/%s/select" % fid, {"lb": "1", "index": 0})
        self.assertEqual(r["captions"]["lbl_v_url"], "7C1167")

        st, r, _ = self.req("POST", "/api/coilmaster/%s/url-click" % fid, {})
        self.assertEqual(r["copy_text"], "7C1167")
        self.assertTrue(r["url"].startswith("http://nlmfangysysv:9084/"))

        st, r, _ = self.req("POST", "/api/coilmaster/%s/select" % fid, {"lb": "1", "index": "x"})
        self.assertEqual(st, 400)
        st, r, _ = self.req("POST", "/api/coilmaster/%s/select" % fid, {"lb": "1", "index": 99})
        self.assertEqual((st, r["code"]), (422, "form_error"))

        st, r, _ = self.req("POST", "/api/coilmaster/%s/close" % fid, {})
        self.assertTrue(r["removed"])
        st, r, _ = self.req("GET", "/api/coilmaster/%s/state" % fid)
        self.assertEqual((st, r["code"]), (404, "form_not_found"))

    def test_open_uses_cache_and_refresh_reads(self):
        """タブを行き来して開き直しても Access を読み直さない。［最新に更新］では読み直す。"""
        self.req("POST", "/api/coilmaster/open", {"refresh": True})
        n0 = self.log_text().count("一時保存のデータを使用")
        st, a, _ = self.req("POST", "/api/coilmaster/open", {})
        st, b, _ = self.req("POST", "/api/coilmaster/open", {})
        self.assertEqual(self.log_text().count("一時保存のデータを使用"), n0 + 2)
        self.assertEqual(a["data_info"]["loaded_at"], b["data_info"]["loaded_at"])
        self.req("POST", "/api/coilmaster/open", {"refresh": True})
        self.assertEqual(self.log_text().count("一時保存のデータを使用"), n0 + 2)
        # 前の画面状態（検索・選択）をそのまま取得できる
        fid = a["form_id"]
        self.req("POST", "/api/coilmaster/%s/filter" % fid, {"keyword": "russia"})
        self.req("POST", "/api/coilmaster/%s/select" % fid, {"lb": "1", "index": 0})
        st, s, _ = self.req("GET", "/api/coilmaster/%s/state" % fid)
        self.assertEqual((s["search_text"], s["lb1_index"], s["summary"]["no"]), ("russia", 0, "7C1167"))

    # ------------------------------------------------------------------ パス設定（マスタ整備画面）
    def test_db_path_setting(self):
        from app_core.config import config_dir
        st, r, _ = self.req("GET", "/api/maintenance/db-path")
        self.assertEqual(st, 200)
        self.assertTrue(r["db_path"].endswith("梱包資材マスタ.sqlite3"))
        original = (r["db_folder"], r["db_file"])
        # 入力チェック
        for bad in ({"db_folder": "", "db_file": "a.accdb"}, {"db_folder": "C:\\x", "db_file": "a.xlsx"},
                    {"db_folder": "C:\\x", "db_file": "sub\\a.accdb"}, {"db_folder": "C:\\x|y", "db_file": "a.accdb"}):
            st, r, _ = self.req("POST", "/api/maintenance/db-path", bad)
            self.assertEqual(st, 400, bad)
        # 接続確認（存在しないパス）
        st, r, _ = self.req("POST", "/api/maintenance/db-path/test",
                            {"db_folder": str(self.env.dir / "nowhere"), "db_file": "x.accdb"})
        self.assertEqual((st, r["connected"], r["exists"]), (200, False, False))
        # 保存（末尾の区切りは自動で付く）→ 設定ファイルと次に開く画面に反映
        folder = "\\\\server2\\share\\新フォルダー"
        st, r, _ = self.req("POST", "/api/maintenance/db-path", {"db_folder": folder, "db_file": "新マスタ.accdb"})
        self.assertEqual(st, 200)
        self.assertEqual(r["db_path"], folder + "\\新マスタ.accdb")
        saved = json.loads((config_dir() / "coilmaster.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["db_folder"], saved["db_file"]), (folder + "\\", "新マスタ.accdb"))
        self.assertIn("filter_nos", saved)                    # 他の設定は残る
        self.assertTrue(Path(r["backup"]).is_file())
        self.req("POST", "/api/coilmaster/open", {})
        log = self.log_text()
        self.assertIn("[LoadFromAccdb] パス=" + folder + "\\新マスタ.accdb", log)
        # 元に戻す
        self.req("POST", "/api/maintenance/db-path", {"db_folder": original[0], "db_file": original[1]})

    def test_filter_nos_setting(self):
        from app_core.config import config_dir
        st, r, _ = self.req("GET", "/api/maintenance/filter-nos")
        original = r["nos"]
        self.assertEqual(len(original), 38)
        st, r, _ = self.req("POST", "/api/maintenance/filter-nos/check", {"text": "7c0103\n9Z9999"})
        self.assertEqual([(i["no"], i["found"], i["nyu"]) for i in r["items"]],
                         [("7c0103", True, "ﾁﾕｳｺﾞｸ"), ("9Z9999", False, "")])
        st, r, _ = self.req("POST", "/api/maintenance/filter-nos", {"text": "  "})
        self.assertEqual(st, 400)
        st, r, _ = self.req("POST", "/api/maintenance/filter-nos", {"text": "7C1167, 7c0103\n2c0106"})
        self.assertEqual(r["nos"], ["7C1167", "7c0103", "2c0106"])
        saved = json.loads((config_dir() / "coilmaster.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["filter_nos"], "7C1167,7c0103,2c0106")
        ch = [x for x in self.records() if x["event"] == "設定変更"][-1]
        self.assertEqual((ch["ok"], ch["detail"]["keys"], ch["detail"]["after"]["filter_nos"]),
                         (True, ["filter_nos"], "7C1167,7c0103,2c0106"))
        self.assertEqual(ch["detail"]["before"]["filter_nos"], ",".join(original))
        st, s, _ = self.req("POST", "/api/coilmaster/open", {})
        self.assertEqual([x[1] for x in s["lb2"]], ["7C1167", "7C0103", "2C0106"])
        self.req("POST", "/api/maintenance/filter-nos", {"text": ",".join(original)})

    # ------------------------------------------------------------------ ログ（記録・状態画面）
    def test_records_and_log_viewer(self):
        from app_core.log_output import pc_name
        self.req("POST", "/api/coilmaster/open", {"refresh": True})
        self.req("POST", "/api/coilmaster/open", {})                 # 一時保存を使った分は記録しない
        rec = [r for r in self.records() if r["event"] == "マスタ読込"]
        self.assertTrue(rec and rec[-1]["ok"] and rec[-1]["detail"]["refresh"])
        self.assertGreater(rec[-1]["detail"]["rows"], 0)
        n = len(rec)
        self.req("POST", "/api/coilmaster/open", {})
        self.assertEqual(len([r for r in self.records() if r["event"] == "マスタ読込"]), n)

        logs = self.core.paths.logs
        (logs / "app.log").write_text("2026/01/01 00:00:00 | INFO | 前の場所のログ 旧ログ行\n", encoding="utf-8")
        other = logs / "coilspec" / ("coilspec_PC-OTHER_%s.log" % time.strftime("%Y%m%d"))
        other.write_text("他の PC の行\n", encoding="utf-8")
        st, r, _ = self.req("GET", "/api/system/logs")
        self.assertEqual(st, 200)
        self.assertEqual((r["status"]["tool_id"], r["status"]["pc"], r["status"]["using"]), ("coilspec", pc_name(), "local"))
        names = {f["name"]: f for f in r["files"]}
        self.assertIn("coilspec_%s_%s.log" % (pc_name(), time.strftime("%Y%m%d")), names)
        self.assertIn("coilspec_記録_%s_%s.jsonl" % (pc_name(), time.strftime("%Y%m%d")), names)
        self.assertEqual(names["app.log"]["where"], "legacy")
        self.assertNotIn(other.name, names)                         # 既定はこの端末のものだけ
        self.assertTrue(all("path" not in f for f in r["files"]))
        st, r2, _ = self.req("GET", "/api/system/logs?all_pc=1")
        self.assertIn(other.name, {f["name"] for f in r2["files"]})
        # 表示（絞り込み）・前の場所のログも読める
        st, v, _ = self.req("GET", "/api/system/logs/view?id=%s&q=LoadFromAccdb" % names["coilspec_%s_%s.log" % (
            pc_name(), time.strftime("%Y%m%d"))]["id"])
        self.assertTrue(v["lines"] and all("LoadFromAccdb" in x for x in v["lines"]))
        st, v, _ = self.req("GET", "/api/system/logs/view?id=%s" % names["app.log"]["id"])
        self.assertIn("旧ログ行", "\n".join(v["lines"]))
        st, v, _ = self.req("GET", "/api/system/logs/view?id=0123456789abcdef")
        self.assertEqual(st, 404)
        # 探す（この端末のログ＋前の場所）
        st, h, _ = self.req("GET", "/api/system/logs/search?q=" + quote("旧ログ行"))
        self.assertEqual([x["file"] for x in h["hits"]], ["app.log"])
        st, h, _ = self.req("GET", "/api/system/logs/search?q=" + quote("他の PC の行"))
        self.assertEqual(h["hits"], [])
        st, h, _ = self.req("GET", "/api/system/logs/search?q=")
        self.assertEqual(st, 400)

    def test_unexpected_error_is_recorded(self):
        @self.core_web.router.route("GET", "/api/test/boom")
        def boom(req):
            raise RuntimeError("テスト用の例外")
        st, r, _ = self.req("GET", "/api/test/boom")
        self.assertEqual((st, r["code"]), (500, "internal"))
        err = [x for x in self.records() if x["event"] == "エラー"]
        self.assertIn("テスト用の例外", err[-1]["message"])
        self.assertEqual(err[-1]["detail"]["path"], "/api/test/boom")
        self.assertIn("テスト用の例外", self.log_text("サーバー"))

    # ------------------------------------------------------------------ マスタ整備
    def test_maintenance_flow(self):
        header = ",".join("H%d" % i for i in range(1, 94))

        def line(c6, c12, c88, c93):
            cells = [""] * 93
            cells[5], cells[11], cells[87], cells[92] = c6, c12, c88, c93
            return ",".join(cells)

        csv_text = "\r\n".join([header, line("x", "コイル", "7C0103", "20211118 新規"),
                                line("x", "板", "7C0104", ""), line("x", "コイル", "7c0103", ""),
                                line("x", "コイル", "2C0001", "２０２１．１．５")]) + "\r\n"
        data = base64.b64encode(csv_text.encode("cp932")).decode()
        st, r, _ = self.req("POST", "/api/maintenance/load", {"filename": "test.csv", "data_b64": data})
        self.assertEqual(st, 200)
        sid = r["info"]["sheet_id"]
        self.assertEqual((r["info"]["encoding"], r["info"]["rows"]), ("cp932", 5))

        st, r, _ = self.req("POST", "/api/maintenance/%s/run" % sid, {"op": "delete_rows"})
        self.assertEqual(r["message"], "全ての条件（空白・****・コイル以外・重複）の処理が完了しました。")
        self.assertEqual(len(r["details"]["deleted"]), 1)
        self.assertEqual(r["details"]["duplicates"], [3])
        st, r, _ = self.req("POST", "/api/maintenance/%s/run" % sid, {"op": "clean93"})
        self.assertEqual(r["message"], "93列目の複雑なパターンをすべて整理しました！")
        self.assertEqual([c["after"] for c in r["details"]["changes"]], ["2021/11/18 新規", "2021/1/5"])

        st, r, _ = self.req("POST", "/api/maintenance/%s/save" % sid, {})
        self.assertEqual(st, 200)
        saved = Path(r["path"])
        self.assertTrue(saved.is_file())
        text = saved.read_bytes().decode("cp932")
        self.assertIn("2021/11/18 新規", text)
        lines = text.strip().split("\r\n")
        # 重複行は行ごと削除（2C0001 行の 93 列目も同じ行のまま）
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[2].split(",")[87], "2C0001")
        self.assertEqual(lines[2].split(",")[92], "2021/1/5")

        st, r, _ = self.req("POST", "/api/maintenance/%s/run" % sid, {"op": "bad"})
        self.assertEqual(st, 400)
        st, r, _ = self.req("POST", "/api/maintenance/nope/run", {"op": "clean93"})
        self.assertEqual(st, 404)
        st, r, _ = self.req("POST", "/api/maintenance/load", {"filename": "x.xlsx", "data_b64": ""})
        self.assertEqual(st, 400)


if __name__ == "__main__":
    unittest.main()
