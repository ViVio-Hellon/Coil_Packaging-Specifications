"""いまの Python 版の答えを見本（core/tests/golden/*.json）として書き出す。Rust 化のあいだだけ使う。
データはすべて架空。実行: python3 tools/golden/capture.py （リポジトリの根で）"""
import base64, http.client, json, os, random, re, shutil, sqlite3, sys, tempfile, threading, time, unicodedata
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT)); sys.dont_write_bytecode = True
OUT = ROOT / "core/tests/golden"
os.environ["COMPUTERNAME"] = "TESTPC"; os.environ["USERNAME"] = "tester"
TBL = "コイル包装仕様マスタ"

def dump(name, data):
    (OUT / name).write_text(json.dumps(data, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
    print(name, (OUT / name).stat().st_size)

# ------------------------------------------------------------ 架空の包装仕様マスタ
FIELDS = "ID 納入先名 用途名 外装形態区分名 包装仕様書№ 指導書ﾒｯｾｰｼﾞ1 指導書ﾒｯｾｰｼﾞ2 外装形態1 外装形態2 外装形態3 外装形態4 内装形態1 内装形態2 内装形態3 内装形態4 内装単位1 修正履歴 作成日付 更新日付".split(" ")
def sample_rows():
    names = ["ｻﾝﾌﾟﾙ ｺｳｷﾞｮｳ", "サンプル コウギョウ", "さんぷる こうぎょう", "ALPHA TEST", "alpha test", "ＡＬＰＨＡ　ＴＥＳＴ", "BETA", "Beta (KK)",
             "ｶﾞｯｺｳ", "ガッコウ", "カッコウ", "ﾊﾟﾈﾙ", "ハネル", "バネル", "ｱｲｳ", "アイウ", "あいう", "123ｼｮｳｶｲ", "１２３ショウカイ",
             "山田見本", "見本商会", "", None, "ヴェルデ", "ｳﾞｪﾙﾃﾞ", "ー長音", "ｰ長音", "ZZZ", "zzz-2", "ZZZ 2", "ｻﾝﾌﾟﾙ ｺｳｷﾞｮｳ", "GAMMA\u3000", " GAMMA", "ﾃｽﾄ･ﾅｶｸﾞﾛ", "テスト・ナカグロ"]
    rows = []
    for i, n in enumerate(names):
        no = "9A%04d" % (i * 7 % 40) if i % 9 else (" 9b%04d " % i if i % 2 else "９Ｃ%04d" % i)
        rows.append([str(i + 1), n, [None, "ﾃｽﾄﾖｳﾄ", "見本用途", ""][i % 4], ["ｽｷｯﾄﾞ", "簡易輸出", None][i % 3], no if i != 20 else None,
                     [None, "見本向け", ""][i % 3], [None, "防錆紙使用"][i % 2], "木枠", ["ﾊﾟﾚｯﾄ", None][i % 2], None, "", "ｽﾘｰﾌﾞ", "乾燥剤\t入", None, None, "1ｺｲﾙ",
                     "2020/1/%d 見本\r\n2行目" % (i % 28 + 1) if i % 5 == 0 else None, "2021/04/01 9:00:00", "2021/04/%02d 9:00:00" % (i % 28 + 1)])
    return rows
ROWS = sample_rows()
def esc(v): return "\\N" if v is None else v.replace("\\", "\\\\").replace("\t", "\\t").replace("\r", "\\r").replace("\n", "\\n").replace("\0", "\\0")
def sample_tsv():
    L = ["#COILMASTER-DUMP\t1", "#NOTE\t試験用の架空データ", "#FIELDS\t" + "\t".join(FIELDS), "#TYPES\t3" + "\t202" * 18, "#COUNT\t%d" % len(ROWS)]
    return "\n".join(L + ["R\t" + "\t".join(esc(v) for v in r) for r in ROWS] + ["#END"]) + "\n"
def make_db(path):
    con = sqlite3.connect(path)
    con.execute('CREATE TABLE "%s" (%s)' % (TBL, ",".join('"%s"' % f for f in FIELDS)))
    con.executemany('INSERT INTO "%s" VALUES (%s)' % (TBL, ",".join("?" * len(FIELDS))), ROWS); con.commit()
    con.execute('CREATE TABLE "型" (a INTEGER, b REAL, c TEXT, 更新日付 DATETIME, e BLOB, "x""y" NUMERIC, f TIMESTAMP)')
    con.executemany('INSERT INTO "型" VALUES (?,?,?,?,?,?,?)', [
        (1, 1.5, None, "2023-04-01 13:05:00", b"\0\xff", 3.0, "2024-01-05"), (-7, 1e16, "ＡＢ", "2023-04-01T03:05", None, 1e300, "2024-01-05 00:00:00"),
        (2**62, 0.1, "", "2014/11/18 14:09:34", b"", 1e-7, "2024-01-05 01:02:03.456"), (0, 123456789012345678.0, "x", "2023-04-01 1:05", None, 12.0, None)]); con.commit(); con.close()
FILTER = "9a0007,9A0014, 9a9999 ,９a0021,,9b0009,9c0000,9A0035"

# ------------------------------------------------------------ 関数ごとの見本
def functions():
    from app.services import vba_compat as V
    from app.services import sheet_cleaning_service as S
    from app.repositories import csv_repository as C
    from app.repositories.access_repository import parse_dump, AccessReadError
    from app.repositories.sqlite_repository import to_text
    rnd = random.Random(7)
    base = [r[1] or "" for r in ROWS] + [r[4] or "" for r in ROWS][:12] + [
        "", " ", "\u3000", "a", "A", "ａ", "Ａ", "ア", "ｱ", "あ", "ァ", "ガ", "ｶﾞ", "カ", "ﾞ", "ﾟ", "゛", "゜", "か\u3099", "ﾊﾟ", "パ", "バ", "ヷ", "ヽ", "ゝ", "ー", "ｰ", "-", "－", "−", "―", "~", "〜", "～",
        "、", "､", "。", "｡", "「", "｢", "・", "･", "①", "Ⅳ", "㈱", "№", "℡", "é", "É", "ß", "İ", "ı", "¥", "￥", "\\", "＼", "¢", "￠", "£", "¬", "￢", "￣", "¦", "￤", "₩", "’", "”", "‘", "😀", "𠮷", "A\u0301", "\u00a0", "髙", "高", "\t", "\n", "ΑΣ", "ΑΣΑ"]
    alphabet = "ｱｲｶﾞﾊﾟアイガパあいがぱAaＡａ1１ -－ー・、/　.(（"
    words = base + ["".join(rnd.choice(alphabet) for _ in range(rnd.randint(1, 8))) for _ in range(60)]
    eng = {}
    F = V.FallbackEngine
    e1 = F("window", "ansi_roundtrip", dict_mode="text_compare"); e2 = F("nls_find", "unicode", dict_mode="ignore_case")
    eng["words"] = words
    eng["compare"] = ["".join("<=>"[e1.compare(a, b) + 1] for b in words) for a in words]
    eng["dict_ignore_case"] = ["".join("01"[e2.dict_equals(a, b)] for b in words) for a in words]
    eng["instr_window"] = [[e1.instr(a, b) for b in words] for a in words]
    eng["instr_find"] = [[e2.instr(a, b) for b in words] for a in words]
    eng["narrow_ansi"] = [e1.strconv_narrow(a) for a in words]
    eng["narrow_unicode"] = [e2.strconv_narrow(a) for a in words]
    eng["narrow_alnum"] = [V.narrow_alnum(a) for a in words]
    eng["trim"] = [e1.trim("\u3000 " + a + " \u3000") for a in words]
    eng["sorted"] = [r[0] for r in V.stable_sort_rows([[str(i), w] for i, w in enumerate(words)], 1, e1)]
    eng["describe"] = [e1.describe(), e2.describe()]
    dump("engine.json", eng)
    # 93 列目の整形
    parts = ["20210813", "2021 8/13", "2021.8.3", "２０２１，０８，１３", "2021、8、13", "2021/ 8 / 13", "2021 ．,8..13", "202108", "99999999999", "21/8/13", " 2021/8/13", "2021/08/13 見本", "2021  08/13", "２０２１　８／１３　全角", "見本 / テスト", "a / b/ c /d", "2021-8-13", "", " ", "２０２１０８１３ＡＢｃ　ﾃｽﾄテスト", "2021/8/131", "2021.8", "\n20210813", "20210813\n20210814", "٢٠٢١٠٨١٣", "2021\t8/13", "2021 \u00a08/13", "2021､8､13", "//  //", "/  /"]
    parts += ["".join(rnd.choice("2021/ .,、　０１２見") for _ in range(rnd.randint(4, 16))) for _ in range(150)]
    clean = [[t, S.clean_revision_text(t, e1, "intent"), S.clean_revision_text(t, e1, "vba"), S.clean_revision_text(t, e2, "vba")] for t in parts]
    # 条件削除
    def cell(c):
        if c == 88: return rnd.choice(["", " ", "****", "\u3000****", "K1", "k1", "Ｋ1", "K2 ", "K2", "K3", "K%d" % rnd.randint(4, 30)])
        if c == 6: return rnd.choice(["納入", "納入", "納入", "", "\u3000"])
        if c == 12: return rnd.choice(["コイル", "コイル", "コイル", "コイル ", "ｺｲﾙ", "板", ""])
        if c == 93: return rnd.choice(parts)
        return rnd.choice(["", "v%d" % rnd.randint(0, 9)])
    sheets = []
    for k in range(40):
        rows = [["H%d" % c for c in range(1, 96)]] + [[cell(c) for c in range(1, rnd.choice([95, 95, 95, 88, 50, 93]) + 1)] for _ in range(rnd.randint(0, 18))]
        if k == 0: rows = []
        if k == 1: rows = [["a"]]
        case = {"in": rows, "del": []}
        for dc in ("ignore_case", "exact"):
            for ds in ("row", "excel_range"):
                ws = S.Worksheet(rows); r = S.delete_rows_with_multiple_conditions(ws, e1, dc, ds)
                case["del"].append({"compare": dc, "scope": ds, "message": r.message, "early": r.exited_early, "details": json.dumps(r.details, ensure_ascii=False), "rows": ws.trimmed_rows(), "raw": [len(x) for x in ws.rows]})
        ws = S.Worksheet(rows); r = S.super_clean_column93(ws, e1, "intent")
        case["clean"] = {"message": r.message, "early": r.exited_early, "details": json.dumps(r.details, ensure_ascii=False), "rows": ws.trimmed_rows()}
        sheets.append(case)
    dump("sheet.json", {"clean": clean, "sheets": sheets, "letters": [S.column_letter(c) for c in range(0, 800)]})
    # CSV
    texts = ["", "a,b\r\n1,2\r\n", "a,b\n\n1", '"a""b","x\r\ny",z\r\n', '"a"b,c', 'a"b,"', '"open\nend', ",,\r\n", "\r\n\r\n", "a\rb\rc", '""', '"",""\n', " \"a\",b", "a,b,", "\ufeffa,b", '"a" ,b', "x\x00y,z", "a\u2028b,c\x0bd\x85e", "a\n\r\nb"]
    texts += ["".join(rnd.choice('ab,"\r\n 見') for _ in range(rnd.randint(1, 25))) for _ in range(300)]
    csvs = [[t, C.parse_csv(t), C.to_csv_text(C.parse_csv(t))] for t in texts]
    raws = [b"", b"abc", "見本".encode(), "見本".encode("cp932"), b"\xef\xbb\xbfa", b"\xef\xbb\xbf\xff", b"\x81", b"a\x81\x20b", b"\xff\xfeA\0", "髙﨑①Ⅳ㈱".encode("cp932"), b"\x80\xa0\xfd\xf0\x40", b"\xfc\x4c\xee\xef", b"ab\x85\x9f\xe0", b"\xfc\xfc"]
    decs = []
    for b in raws:
        try: t, e = C.decode_bytes(b); decs.append([base64.b64encode(b).decode(), e, t, None])
        except UnicodeDecodeError as x: decs.append([base64.b64encode(b).decode(), None, None, "RAISE " + str(x)])
        except ValueError as x: decs.append([base64.b64encode(b).decode(), None, None, str(x)])
    stems = [[n, C.safe_stem(n)] for n in ["a.csv", "見本.txt", ".csv", "a.b.csv", "a:b?.csv", " x .csv", "/p/q.csv", "x" * 100 + ".csv", "..", "a/..", "", "con\x01.csv", "a.", "a. .csv", "C:\\d\\e.csv"]]
    dec1 = {}
    for b in range(256):
        try: dec1["%02x" % b] = bytes([b]).decode("cp932")
        except UnicodeDecodeError: pass
    dbl = {}
    for a in range(0x81, 0x100):
        if "%02x" % a in dec1: continue
        line = ""
        for b in range(256):
            try:
                t = bytes([a, b]).decode("cp932"); line += t if len(t) == 1 else "\ufffd"
            except UnicodeDecodeError: line += "\ufffd"
        dbl["%02x" % a] = line
    enc = {}
    for cp in range(0x10000):
        if 0xD800 <= cp < 0xE000: continue
        try: h = chr(cp).encode("cp932").hex()
        except UnicodeEncodeError: continue
        if bytes.fromhex(h).decode("cp932") != chr(cp) or len(h) == 2: enc["%04x" % cp] = h
    encall = "".join("1" if _enc(cp) else "0" for cp in range(0x10000))
    import hashlib
    encmap = hashlib.sha256("".join(_enc(cp) or "-" for cp in range(0x10000)).encode()).hexdigest()
    dump("csv.json", {"parse": csvs, "decode": decs, "stems": stems, "cp932_1": dec1, "cp932_2": dbl, "cp932_enc_sha256": encmap})
    # 読込結果の解析
    H = "#COILMASTER-DUMP\t1\n"
    dumps = ["", "x", H, H + "#END\n", H + "#FIELDS\ta\tb\n#TYPES\t202\t3\n#COUNT\t2\nR\t\\N\t\\\\x\\t\\r\\n\\0\\q\\\nR\t\\E\t\\XByte()\n#END\n", H + "#FIELDS\ta\n#COUNT\t5\r\nR\tx\r\n\n#END", H + "R\tx\n#END", H + "#FIELDS\ta\nR\tx\ty\n#END",
             H + "#ERROR\tCONNECT\t-2147467259\tだめ\\tです\tACE\n", H + "#ERROR\tOPEN\tzz\n", H + "#FIELDS\ta\nR\tx\n", H + "#FIELDS\nR\n#END", "\ufeff" + H + "#FIELDS\ta\n#COUNT\tx\nR\t\\X\\\\\nR\t\\X\\\\\n#END\n", sample_tsv()]
    ds = []
    for t in dumps:
        try: m = parse_dump(t, "src"); ds.append([t, {"f": m.field_names, "t": m.field_types, "r": m.rows, "c": m.declared_count, "w": m.warnings}, None])
        except AccessReadError as x: ds.append([t, None, [x.stage, x.number, x.description, x.source]])
    dump("dumps.json", ds)
    fl = [0.0, -0.0, 1.5, 3.0, 1e15, 1e16, 999999999999999.0, 1e22, 1e-4, 1e-5, 0.1, 1/3, 1e300, 5e-324, -2.5, 123456789.125, 1e17, 12345678901234567.0]
    fl += [rnd.uniform(-1, 1) * 10 ** rnd.randint(-20, 25) for _ in range(200)]
    dump("floats.json", [[f.hex(), to_text(f, False)[0]] for f in fl])

def _enc(cp):
    if 0xD800 <= cp < 0xE000: return ""
    try: return chr(cp).encode("cp932").hex()
    except UnicodeEncodeError: return ""

# ------------------------------------------------------------ 接続監視（時計は差し替え）
def monitor():
    import logging
    mt = lambda t: re.sub(r"\d\d:\d\d:\d\d", "<hms>", re.sub(r"\d{4}/\d\d/\d\d \d\d:\d\d:\d\d", "<t>", t))   # 時計の地域に依らないように
    from app_core.client_monitor import ClientMonitor
    from app_core.config import MonitorConfig
    from app_core.jobs import JobTracker
    rnd = random.Random(11); traces = []
    ev = ["background", "freeze", "pagehide-persisted", "foreground", "resume", "sleep-resume", "online", "pageshow", "closed", "zzz", " Hidden "]
    for k in range(24):
        over = {} if k % 3 else {"silent_client_hold_sec": rnd.choice([0, 600, 3600]), "background_timeout_sec": rnd.choice([0, 900]), "lost_client_retention_sec": rnd.choice([60, 3600]), "auto_exit_enabled": rnd.random() > .2}
        cfg = MonitorConfig(**over); clk = {"w": 1767225600.0, "m": 1000.0}; exits = []; jobs = JobTracker()
        lg = logging.getLogger("g%d" % k); lg.propagate = False; lines = []
        class H(logging.Handler):
            def emit(self, r): lines.append(r.getMessage())
        lg.handlers[:] = [H()]; lg.setLevel(20)
        m = ClientMonitor(cfg, jobs, lg, exits.append, lambda: clk["w"], lambda: clk["m"])
        steps = []; job = None
        for _ in range(120):
            op = rnd.choice(["tick"] * 9 + ["register", "heartbeat", "signal", "signal", "sleep", "jump", "job", "long"])
            c = rnd.choice(["client-a1", "client-b2", "client-c3"]); vis = rnd.choice(["visible", "hidden"]); a = [op]
            if op == "tick": clk["w"] += 5; clk["m"] += 5; r = m.tick()
            elif op == "long":
                n = rnd.choice([30, 130, 400]); a.append(n)
                for _ in range(n): clk["w"] += 5; clk["m"] += 5; r = m.tick()
            elif op == "sleep": d = rnd.choice([20, 100, 30000]); mc = rnd.random() > .5; a += [d, mc]; clk["w"] += d; clk["m"] += d if mc else 0; r = m.tick()
            elif op == "jump": d = rnd.choice([-3600, 3600]); a.append(d); clk["w"] += d; r = None
            elif op == "job":
                if job: job.__exit__(None, None, None); job = None
                else: job = jobs.track("試験"); job.__enter__()
                r = jobs.count()
            elif op == "register": a += [c, vis]; r = m.register(c, "/", vis, "UA")
            elif op == "heartbeat": a += [c, vis]; r = m.heartbeat(c, vis, "/x", rnd.choice(["", "manual"])); a.append(m._clients[c].last_event.split(":")[1])
            else: e = rnd.choice(ev); v = rnd.choice(["", vis]); g = rnd.choice([None, 1234]); a += [c, e, v, g]; r = m.signal(c, e, v, "/", {"gap_ms": g} if g else {})
            s = m.status(); s["jobs"] = len(s["jobs"])
            steps.append([a, mt(json.dumps(r, ensure_ascii=False)), mt(json.dumps(s, ensure_ascii=False)) if len(steps) % 9 == 0 else None])
        traces.append({"cfg": over, "steps": steps, "exits": exits, "log": lines})
    dump("monitor.json", traces)

# ------------------------------------------------------------ 設定の読込
def settings():
    from app_core.config import ConfigError, load_app_config
    from app import settings as A
    from app.repositories.settings_repository import update_json, ConfigConflict
    cases = []
    good = {n: json.loads((ROOT / "config" / (n + ".json")).read_text(encoding="utf-8")) for n in ("app_config", "coilmaster", "vba_compat", "maintenance")}
    good["coilmaster"].update(db_folder="\\\\server\\share\\", db_file="見本.sqlite3", target_url="http://example.invalid/", filter_nos=FILTER)
    loaders = {"app_config": load_app_config, "coilmaster": A.load_coilmaster_settings, "vba_compat": A.load_vba_compat_settings, "maintenance": A.load_maintenance_settings}
    var = {"app_config": [["logging", 1], ["logging", {"tool_id": "Bad"}], ["logging", {"tool_id": 3}], ["logging", {"retention_days": -1}], ["logging", {"shared_retry_sec": 0}], ["logging", {"retention_days": True}], ["logging", {"level": "debug", "output_dir": "  /x "}], ["monitor", []], ["monitor", {"heartbeat_interval_sec": 0}], ["monitor", {"foreground_timeout_sec": 10}], ["monitor", {"watchdog_interval_sec": 0}], ["monitor", {"auto_exit_enabled": 1}], ["monitor", {"auto_exit_idle_minutes": 5}], ["monitor", {"heartbeat_interval_sec": 1.5}], ["app_name", 1], ["app_name", "別名"]],
           "coilmaster": [["data_source", "x"], ["data_source", 1], ["data_source", "access"], ["data_source", "dump_file"], ["sqlite", 1], ["sqlite", {"busy_timeout_sec": -1}], ["sqlite", {"busy_timeout_sec": True}], ["sqlite", {"retries": 21}], ["sqlite", {"retries": 1.0}], ["sqlite", {"retry_wait_sec": 0.5}], ["freshness_check_sec", -1], ["cscript", []], ["cscript", {"paths": [1]}], ["cscript", {"paths": "x"}], ["cscript", {"timeout_sec": 0}], ["lb1_index_mode", "x"], ["dump_file", ""], ["db_folder", ""], ["db_file", None], ["table_name", 1], ["target_url", ""], ["filter_nos", ""], ["filter_nos", 1], ["search_fields", []], ["search_fields", ["a", ""]], ["search_fields", ["納入先名"]], ["data_cache_minutes", "1"], ["data_cache_minutes", 0], ["provider", ""]],
           "vba_compat": [["dict_mode", "x"], ["text_engine", "x"], ["instr_mode", "x"], ["strconv_mode", "x"], ["trim_chars", ""], ["trim_chars", " "], ["locale", "ja-JP"], ["locale", 1]],
           "maintenance": [["duplicate_scope", "x"], ["narrow_mode", "x"], ["duplicate_compare", "x"], ["preview_rows", 0], ["max_upload_mb", -1], ["preview_rows", 3.7], ["output_dir", "/tmp/見本"], ["sessions_max", 1]]}
    tmp = Path(tempfile.mkdtemp()); os.environ["APP_CONFIG_DIR"] = str(tmp)
    def run(file, raw):
        for n in good: (tmp / (n + ".json")).write_text(json.dumps(good[n], ensure_ascii=False), encoding="utf-8")
        if raw is None: (tmp / (file + ".json")).unlink()
        else: (tmp / (file + ".json")).write_bytes(raw)
        try:
            s = loaders[file](); d = {k: (v if not hasattr(v, "__dict__") else v.__dict__) for k, v in s.__dict__.items()}
            d = {k: (str(v) if isinstance(v, Path) else v) for k, v in d.items()}; 
            if file == "coilmaster": d.update(db_path=s.db_path, label=s.source_label, ext=list(s.allowed_extensions)); d.pop("dump_file")
            return d, None
        except ConfigError as x: return None, x.message
    for f in good:
        cases.append([f, base64.b64encode(json.dumps(good[f], ensure_ascii=False).encode()).decode(), *run(f, json.dumps(good[f], ensure_ascii=False).encode())])
        cases.append([f, None, *run(f, None)])
        for raw in (b"{ ", b"[1]", b"\xef\xbb\xbf{}", b'{"a":1,}'): cases.append([f, base64.b64encode(raw).decode(), *run(f, raw)])
        for k, v in var[f]:
            d = dict(good[f]); d[k] = v; raw = json.dumps(d, ensure_ascii=False).encode(); cases.append([f, base64.b64encode(raw).decode(), *run(f, raw)])
        for k in good[f]:
            d = dict(good[f]); d.pop(k); raw = json.dumps(d, ensure_ascii=False).encode(); cases.append([f, base64.b64encode(raw).decode(), *run(f, raw)])
    p = tmp / "u.json"; ups = []
    for raw, ch, ex in [(b'{"a": 1, "b": [], "c": {}, "d": [1, {"x": 1.50}], "e": 10.0, "f": "\\u898b\xe6\x9c\xac", "g": null}', {"a": "\\\\s\\見"}, {"a": 1}), (b"\xef\xbb\xbf{}", {"z": "\x01\x7f\"/"}, None), (b'{"a": 1}', {"a": 2}, {"a": 1.0}), (b'{"a": 1}', {"a": 2}, {"a": 3, "b": 1})]:
        p.write_bytes(raw)
        try: update_json(p, ch, tmp / "bk", ex); ups.append([base64.b64encode(raw).decode(), ch, ex, p.read_text(encoding="utf-8")])
        except ConfigConflict as x: ups.append([base64.b64encode(raw).decode(), ch, ex, {"conflict": x.keys}])
    shutil.rmtree(tmp); dump("settings.json", {"cases": cases, "update": ups})

# ------------------------------------------------------------ 画面と API（1 回の利用の流れを通しで）
class Srv:
    def __init__(self, source):
        self.tmp = Path(tempfile.mkdtemp(prefix="g_")); t = self.tmp
        shutil.copytree(ROOT / "config", t / "config"); make_db(t / "見本.sqlite3"); (t / "sample.tsv").write_text(sample_tsv(), encoding="utf-8")
        cm = json.loads((t / "config/coilmaster.json").read_text(encoding="utf-8"))
        cm.update(data_source=source, db_folder=str(t) + "/", db_file="見本.sqlite3", dump_file=str(t / "sample.tsv"), target_url="http://example.invalid/#!/x?mode=1", filter_nos=FILTER)
        cm["sqlite"] = {"busy_timeout_sec": 0.1, "retries": 1, "retry_wait_sec": 0.1}
        (t / "config/coilmaster.json").write_text(json.dumps(cm, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        vc = json.loads((t / "config/vba_compat.json").read_text(encoding="utf-8")); vc["text_engine"] = "fallback"; (t / "config/vba_compat.json").write_text(json.dumps(vc), encoding="utf-8")
        os.environ["APP_CONFIG_DIR"] = str(t / "config"); os.environ["APP_LOCAL_BASE"] = str(t / "local")
        from app import create_app
        from app_core.client_monitor import ClientMonitor
        from app_core.config import load_app_config
        from app_core.context import CoreContext
        from app_core.jobs import JobTracker
        from app_core.log_output import create_log_output
        from app_core.logging_setup import setup_logging
        from app_core.paths import RuntimePaths
        from app_core.web import AppHTTPServer
        cfg = load_app_config(); paths = RuntimePaths(cfg.app_id).ensure(); self.out = create_log_output(cfg, paths)
        lg = setup_logging(self.out, ["server", "monitor", "app"]); jobs = JobTracker()
        self.stops = []; self.core = CoreContext(cfg, paths, lg, jobs, ClientMonitor(cfg.monitor, jobs, lg["monitor"]), "f" * 32, "secret", self.stops.append, log_output=self.out, events=self.out.events)
        web = create_app(self.core); self.h = AppHTTPServer(("127.0.0.1", 0), web); self.port = self.h.server_address[1]; web.set_bound_port(self.port); self.core.port = self.port; self.core.ready = True; self.core.stage = "ready"
        threading.Thread(target=self.h.serve_forever, daemon=True).start(); self.steps = []; self.vars = {}
    def http(self, method, path, body=None, raw=None, headers=None, keep=None):
        real = path; 
        for k, v in self.vars.items(): real = real.replace("{{%s}}" % k, v)
        h = {"Host": "127.0.0.1:%d" % self.port}; h.update({k: v.replace("{{port}}", str(self.port)) for k, v in (headers or {}).items()})
        data = raw.encode() if raw is not None else (json.dumps(body, ensure_ascii=False).replace("{{tmp}}", str(self.tmp)).encode() if body is not None else None)
        c = http.client.HTTPConnection("127.0.0.1", self.port); c.request(method, real, body=data, headers=h); r = c.getresponse(); b = r.read()
        text = b.decode("utf-8")
        if keep:
            for k, key in keep.items(): self.vars[k] = re.search(r'"%s": "([^"]*)"' % key, text).group(1)
        hd = {k: v for k, v in r.getheaders() if k not in ("Date", "Server", "Content-Length")}
        self.steps.append({"do": "http", "method": method, "path": path, "headers": headers or {}, "raw": raw if raw is not None else (json.dumps(body, ensure_ascii=False) if body is not None else None), "keep": keep or {}, "status": r.status, "reply_headers": hd, "reply": self.norm(text)})
        return text
    def norm(self, t):
        t = t.replace(str(self.tmp), "<TMP>").replace("127.0.0.1:%d" % self.port, "<HOST>")
        t = re.sub(r"\b[0-9a-f]{32}\b", "<hex32>", t); t = re.sub(r"\b[0-9a-f]{16}\b", "<hex16>", t)
        t = re.sub(r'"(loaded_at|at|today|last_seen|background_since|updated|started_at|date)": "[^"]*"', r'"\1": "<t>"', t)
        t = re.sub(r'"(read_ms|silence_sec|idle_sec|grace_remaining_sec|pid|port|size|mtime|elapsed_sec)": [0-9.]+', r'"\1": 0', t)
        t = re.sub(r'"python": "[^"]*", "python_version": "[^"]*", ', "", t)
        t = re.sub(r'(&quot;|")version(&quot;|"): (&quot;|")[^"&]*(&quot;|")', r'\1version\2: \3<v>\4', t)
        t = re.sub(r"_\d{8}_\d{6}", "_<ts>", t); t = re.sub(r"_\d{8}\.", "_<day>.", t); t = re.sub(r'"\d\d:\d\d:\d\d ', '"<hms> ', t)
        t = re.sub(r'"app_root": "[^"]*"', '"app_root": "<root>"', t)
        return t
    def sql(self, s): 
        con = sqlite3.connect(self.tmp / "見本.sqlite3"); con.execute(s); con.commit(); con.close(); self.steps.append({"do": "sql", "sql": s})
    def write(self, rel, text): (self.tmp / rel).write_text(text, encoding="utf-8"); self.steps.append({"do": "write", "rel": rel, "text": text.replace(str(self.tmp), "{{tmp}}")})
    def config(self, **ch):
        p = self.tmp / "config/coilmaster.json"; d = json.loads(p.read_text(encoding="utf-8")); d.update(ch); p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8"); self.steps.append({"do": "config", "changes": ch})
    def file(self, rel): self.steps.append({"do": "file", "rel": rel, "text": self.norm((self.tmp / rel).read_bytes().decode("utf-8"))})
    def saved(self):
        d = self.tmp / "local/work/output"; self.steps.append({"do": "saved", "files": sorted([re.sub(r"_\d{8}_\d{6}", "_<ts>", p.name), base64.b64encode(p.read_bytes()).decode()] for p in d.iterdir())})
    def logs(self, kind, ext="log"):
        self.out.flush(); t = ""
        for p in sorted((self.tmp / "local/logs/coilspec").iterdir()):
            if re.fullmatch("coilspec_" + (kind + "_" if kind else "") + r"TESTPC_\d{8}\." + ext, p.name): t += p.read_text(encoding="utf-8")
        L = t.splitlines() if ext == "jsonl" else [re.sub(r"^[^|]*\| (\S+) +\| pid=\d+ \| (\w+) \| ", r"\1|\2|", x) for x in t.split("\n")]
        self.steps.append({"do": "logs", "kind": kind, "ext": ext, "lines": [re.sub(r"\d+ ms|\d\d\d\d/\d\d/\d\d \d\d:\d\d:\d\d", "<n>", re.sub(r'"ts": "[^"]*"', '"ts": "<t>"', self.norm(x))) for x in L]})
    def end(self): self.h.shutdown(); self.h.server_close(); self.out.close(); shutil.rmtree(self.tmp); return self.steps

def flow(source):
    s = Srv(source); g = lambda p, **k: s.http("GET", p, **k); P = lambda p, b=None, **k: s.http("POST", p, b if b is not None or "raw" in k else {}, **k)
    for p in ("/", "/maintenance", "/system", "/static/css/app.css", "/static/js/coilmaster.js", "/nope", "/static/../app/__init__.py", "/static/%2e%2e/x", "/api/health", "/favicon.ico"):
        g(p) if not p.startswith("/static/") or ".." in p or "%" in p else s.http("HEAD", p)
    g("/api/health", headers={"Origin": "null"}); g("/api/health", headers={"Origin": "http://127.0.0.1:{{port}}"}); g("/api/health", headers={"Host": "evil.example:80"}); P("/api/coilmaster/open", headers={"Origin": "http://evil.example"})
    s.http("PUT", "/api/health") if False else None; s.http("OPTIONS", "/api/health"); P("/api/health"); P("/nope"); g("/api/coilmaster/open")
    P("/api/coilmaster/open", raw="{bad"); P("/api/coilmaster/open", raw="[1]"); P("/api/coilmaster/open", raw="")
    P("/api/coilmaster/open", {}, keep={"f": "form_id"}); F = "/api/coilmaster/{{f}}"
    g(F + "/state"); g(F + "/freshness")
    for kw in ("sample", "さんぷる", "ｻﾝﾌﾟﾙ", "ＡＬＰＨＡ", "ぱねる", "ハネル", "9a00", "９ａ０００７", "見本用途", " 　", "無い", "・", "ー", ""): P(F + "/filter", {"keyword": kw})
    P(F + "/filter", {"keyword": 1}); P(F + "/filter", {"keyword": "x" * 1001}); P(F + "/filter", {})
    for i in range(len(ROWS)): P(F + "/select", {"lb": "1", "index": i})
    P(F + "/select", {"lb": "1", "index": len(ROWS) - 1}); P(F + "/select", {"lb": "1", "index": 99}); P(F + "/select", {"lb": "1", "index": -1}); P(F + "/select", {"lb": "1", "index": -2})
    for i in range(6): P(F + "/select", {"lb": 2, "index": i}); P(F + "/url-click")
    for b in ({"lb": "3", "index": 0}, {"lb": "1", "index": True}, {"lb": "1", "index": 1.0}, {"lb": "1"}, {"lb": "1", "index": "0"}): P(F + "/select", b)
    P(F + "/filter", {"keyword": "test"}); P(F + "/select", {"lb": "1", "index": 1}); g(F + "/state")
    P("/api/coilmaster/zzz/filter", {}); g("/api/coilmaster/zzz/state")
    P("/api/system/clipboard", {"text": 1}); P("/api/system/clipboard", {"text": "x"}); P("/api/system/clipboard", {"text": "x" * 10001})
    P("/api/coilmaster/open", {}); P("/api/coilmaster/open", {"refresh": True})
    if source == "sqlite":
        s.sql('UPDATE "%s" SET "用途名" = \'更新済\' WHERE ID = \'4\'' % TBL); g(F + "/freshness"); P("/api/coilmaster/open", {}, keep={"f": "form_id"}); g(F + "/freshness")
        s.config(table_name="無い表"); g(F + "/freshness"); P("/api/coilmaster/open", {}); s.config(table_name="型"); P("/api/coilmaster/open", {}); s.config(table_name=TBL)
        s.config(filter_nos=""); P("/api/coilmaster/open", {}); s.config(filter_nos=FILTER)
        s.config(lb1_index_mode="vba_raw_index", search_fields=["納入先名"]); P("/api/coilmaster/open", {}, keep={"f": "form_id"}); P(F + "/filter", {"keyword": "test"}); P(F + "/select", {"lb": "1", "index": 0}); P(F + "/select", {"lb": "1", "index": 1}); s.config(lb1_index_mode="selected_row")
        s.write("config/coilmaster.json.bak", "x"); s.config(db_file="無い.sqlite3"); P("/api/coilmaster/open", {}); P("/api/maintenance/filter-nos/check", {"text": "a"}); s.config(db_file="見本.sqlite3")
        s.write("こわれた.db", "not a database " * 50); P("/api/maintenance/db-path/test", {"db_folder": "{{tmp}}/", "db_file": "こわれた.db"})
    P(F + "/close"); P(F + "/close"); g(F + "/state")
    # マスタ整備: 場所と№
    g("/api/maintenance/db-path"); g("/api/maintenance/settings"); g("/api/maintenance/filter-nos")
    for b in ({}, {"db_folder": "", "db_file": "a.db"}, {"db_folder": "x|y", "db_file": "a.db"}, {"db_folder": "x", "db_file": "s\\a.db"}, {"db_folder": "x", "db_file": "a.xlsx"}, {"db_folder": "x", "db_file": "c:a.db"}, {"db_folder": "x" * 501, "db_file": "a.db"}, {"db_folder": 1, "db_file": "a"}): P("/api/maintenance/db-path/test", b)
    P("/api/maintenance/db-path/test", {"db_folder": "{{tmp}}/", "db_file": "見本.sqlite3"}); P("/api/maintenance/db-path/test", {"db_folder": "{{tmp}}/無い/", "db_file": "x.db"})
    P("/api/maintenance/filter-nos/check", {"text": "9a0007\n９A００１４、9b0009　zz"}); P("/api/maintenance/filter-nos/check", {}); P("/api/maintenance/filter-nos/check", {"text": None})
    P("/api/maintenance/filter-nos", {"text": " ,"}); P("/api/maintenance/filter-nos", {"text": "x" * 41}); P("/api/maintenance/filter-nos", {"text": ",".join("n%d" % i for i in range(501))})
    P("/api/maintenance/filter-nos", {"text": "9a0014 9a0007", "before": {"filter_nos": "違う"}}); P("/api/maintenance/filter-nos", {"text": "9a0014 9a0007", "before": {"filter_nos": FILTER}}); s.file("config/coilmaster.json"); P("/api/coilmaster/open", {})
    P("/api/maintenance/db-path", {"db_folder": "\\\\server\\新しい", "db_file": " 別.sqlite3 ", "before": "x"}); P("/api/maintenance/db-path", {"db_folder": "{{tmp}}/", "db_file": "見本.sqlite3"})
    # マスタ整備: CSV
    rnd = random.Random(3); rows = [["H%d" % i for i in range(1, 96)]]
    for i in range(12):
        r = ["%d-%d" % (i, c) for c in range(1, 96)]; r[5] = "" if i == 3 else "見本"; r[11] = "板" if i == 5 else "コイル"; r[87] = ["", "****", "N1", "n1"][i % 4] if i < 8 else "N%d" % i; r[92] = ["20210813 見本", "２０２１　８／１３", "", "2021、8、13, a\"b"][i % 4]; rows.append(r)
    import csv, io
    buf = io.StringIO(newline=""); csv.writer(buf).writerows(rows); txt = buf.getvalue(); b64 = lambda b: base64.b64encode(b).decode()
    for b in ({"filename": "a.xlsx"}, {"filename": "a.csv", "data_b64": "@@"}, {"filename": "a.csv", "data_b64": "YQ"}, {"filename": "a.csv", "data_b64": b64(b"\x81")}, {"data_b64": ""}): P("/api/maintenance/load", b)
    for name, raw in (("見本.csv", txt.encode("cp932")), ("u:8.TXT", b"\xef\xbb\xbf" + txt.encode()), ("small.csv", "a,b\n1,\"x\ny\"\n,\n".encode())):
        P("/api/maintenance/load", {"filename": name, "data_b64": b64(raw)}, keep={"s": "sheet_id"}); M = "/api/maintenance/{{s}}"
        P(M + "/run", {"op": "x"}); P(M + "/run", {"op": "delete_rows"}); P(M + "/save"); P(M + "/run", {"op": "clean93"}); P(M + "/reset"); P(M + "/run", {"op": "clean93"}); P(M + "/run", {"op": "delete_rows"}); g(M + "/info"); g(M + "/preview?offset=2&limit=3"); g(M + "/preview?offset=x&limit=y"); g(M + "/preview?offset=-5&limit=99999"); P(M + "/save"); P(M + "/save"); s.saved()
    P("/api/maintenance/zz/save"); P("/api/maintenance/zz/run", {"op": "clean93"}); g("/api/maintenance/zz/info")
    # 接続監視・状態・ログ
    c = {"client_id": "abc", "page": "/", "visibility": "visible"}
    P("/api/client/register", c); P("/api/client/heartbeat", dict(c, reason="manual")); P("/api/client/signal", dict(c, event="background", visibility="hidden")); P("/api/client/signal", dict(c, event="resume", detail={"gap_ms": 5})); P("/api/client/signal", dict(c, event="zz", detail=1)); g("/api/status")
    P("/api/client/signal", dict(c, event="closed")); P("/api/client/signal", {"client_id": "abc", "event": "closed"}); P("/api/client/register", {}); P("/api/client/register", {"client_id": "x" * 65}); P("/api/client/register", raw="[]"); P("/api/client/register", raw="{"); P("/api/client/signal", dict(c, event="closed"))
    s.write("local/logs/app.log", "前の場所の行 ABC\nもう1行\n"); g("/api/system/logs/search?q=" + "abc"); g("/api/system/logs/search?q="); g("/api/system/logs/search?q=x&days=z"); g("/api/system/logs/view?id=0")
    P("/api/shutdown", {}); P("/api/shutdown", {"token": "bad"}); P("/api/shutdown", {"confirm": True}); 
    s.logs(""); s.logs("記録", "jsonl")
    P("/api/shutdown", {"confirm": True, "reason": "画面の［終了］"}, headers={"Origin": "http://127.0.0.1:{{port}}"})
    return s.end()

if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True); (OUT / "sample.tsv").write_text(sample_tsv(), encoding="utf-8")
    functions(); settings(); 
    dump("http_sqlite.json", flow("sqlite")); dump("http_dump_file.json", flow("dump_file")); monitor()
