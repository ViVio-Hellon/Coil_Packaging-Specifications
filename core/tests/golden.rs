//! 前の版(Python)の答え(tests/golden/*.json)と同じか。見本のデータはすべて架空
use std::cmp::Ordering;
use std::path::{Path, PathBuf};

use base64::Engine as _;
use coil_core::config::{self, CompatSettings, MonitorConfig};
use coil_core::monitor::{Clock, Jobs, Monitor};
use coil_core::sheet::{self, Sheet};
use coil_core::vba::{self, Engine};
use coil_core::{access, cp932, csvio, pyjson, settings_file, sqlite};
use serde_json::{json, Map, Value};
use sha2::Digest;

fn golden(name: &str) -> Value {
    let p = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/golden").join(name);
    serde_json::from_slice(&std::fs::read(p).unwrap()).unwrap()
}
fn b64(s: &Value) -> Vec<u8> {
    base64::engine::general_purpose::STANDARD.decode(s.as_str().unwrap()).unwrap()
}
fn strings(v: &Value) -> Vec<String> {
    v.as_array().unwrap().iter().map(|x| x.as_str().unwrap().to_string()).collect()
}
fn table(v: &Value) -> Vec<Vec<String>> {
    v.as_array().unwrap().iter().map(strings).collect()
}
fn engine(instr: &str, strconv: &str, dict: &str) -> Engine {
    Engine::new(&CompatSettings {
        text_engine: "fallback".into(), locale: String::new(), instr_mode: instr.into(), strconv_mode: strconv.into(), trim_chars: " \u{3000}".into(), dict_mode: dict.into(),
    }).unwrap()
}

#[test]
fn text_engine() {
    let g = golden("engine.json");
    let w = strings(&g["words"]);
    let e1 = engine("window", "ansi_roundtrip", "text_compare");
    let e2 = engine("nls_find", "unicode", "ignore_case");
    for (i, a) in w.iter().enumerate() {
        let cmp: String = w.iter().map(|b| match e1.compare(a, b) { Ordering::Less => '<', Ordering::Equal => '=', Ordering::Greater => '>' }).collect();
        assert_eq!(cmp, g["compare"][i], "compare {a:?}");
        let dict: String = w.iter().map(|b| if e2.dict_equals(a, b) { '1' } else { '0' }).collect();
        assert_eq!(dict, g["dict_ignore_case"][i], "dict {a:?}");
        assert_eq!(json!(w.iter().map(|b| e1.instr(a, b)).collect::<Vec<_>>()), g["instr_window"][i], "instr_window {a:?}");
        assert_eq!(json!(w.iter().map(|b| e2.instr(a, b)).collect::<Vec<_>>()), g["instr_find"][i], "instr_find {a:?}");
        assert_eq!(e1.strconv_narrow(a), g["narrow_ansi"][i], "narrow_ansi {a:?}");
        assert_eq!(e2.strconv_narrow(a), g["narrow_unicode"][i], "narrow_unicode {a:?}");
        assert_eq!(vba::narrow_alnum(a), g["narrow_alnum"][i]);
        assert_eq!(e1.trim(&format!("\u{3000} {a} \u{3000}")), g["trim"][i]);
    }
    let mut order: Vec<usize> = (0..w.len()).collect();
    order.sort_by(|a, b| e1.compare(&w[*a], &w[*b]));
    assert_eq!(order.iter().map(usize::to_string).collect::<Vec<_>>(), strings(&g["sorted"]));
    assert_eq!(json!([e1.describe(), e2.describe()]), g["describe"]);
}

#[test]
fn sheet_operations() {
    let g = golden("sheet.json");
    let e = engine("window", "ansi_roundtrip", "text_compare");
    let e2 = engine("nls_find", "unicode", "text_compare");
    for c in g["clean"].as_array().unwrap() {
        let t = c[0].as_str().unwrap();
        assert_eq!(json!([t, sheet::clean_revision(t, &e, "intent"), sheet::clean_revision(t, &e, "vba"), sheet::clean_revision(t, &e2, "vba")]), *c);
    }
    for (k, s) in g["sheets"].as_array().unwrap().iter().enumerate() {
        for d in s["del"].as_array().unwrap() {
            let mut w = Sheet { rows: table(&s["in"]) };
            let r = sheet::delete_rows(&mut w, &e, d["compare"].as_str().unwrap(), d["scope"].as_str().unwrap());
            assert_eq!(pyjson::dumps(&r.details), d["details"], "sheet {k}");
            assert_eq!(json!([r.message, r.message.is_none(), w.trimmed(), w.rows.iter().map(Vec::len).collect::<Vec<_>>()]), json!([d["message"], d["early"], d["rows"], d["raw"]]), "sheet {k}");
        }
        let mut w = Sheet { rows: table(&s["in"]) };
        let r = sheet::clean93(&mut w, &e, "intent");
        assert_eq!(pyjson::dumps(&r.details), s["clean"]["details"], "sheet {k}");
        assert_eq!(json!([r.message, w.trimmed()]), json!([s["clean"]["message"], s["clean"]["rows"]]), "sheet {k}");
    }
    for (c, l) in g["letters"].as_array().unwrap().iter().enumerate() {
        assert_eq!(sheet::column_letter(c), *l);
    }
}

#[test]
fn csv_and_encoding() {
    let g = golden("csv.json");
    for c in g["parse"].as_array().unwrap() {
        let t = c[0].as_str().unwrap();
        let rows = csvio::parse(t).unwrap();
        assert_eq!(json!(rows), c[1], "{t:?}");
        assert_eq!(csvio::to_text(&rows), c[2], "{t:?}");
    }
    for c in g["decode"].as_array().unwrap() {
        match csvio::decode_bytes(&b64(&c[0])) {
            Ok((t, e)) => assert_eq!(json!([e, t]), json!([c[1], c[2]])),
            // BOM 付きの壊れた UTF-8 だけは、前の版が英語の文を出していた(文だけ日本語にした)
            Err(e) => assert!(c[3] == json!(e) || c[3].as_str().unwrap().starts_with("RAISE 'utf-8'"), "{e} / {}", c[3]),
        }
    }
    for c in g["stems"].as_array().unwrap() {
        let n = c[0].as_str().unwrap();
        if cfg!(windows) && n.contains(['\\', ':']) { continue; }
        assert_eq!(csvio::safe_stem(n), c[1], "{n:?}");
    }
    for b in 0..=255u8 {
        assert_eq!(cp932::decode_one(b).map(String::from), g["cp932_1"][format!("{b:02x}")].as_str().map(str::to_string), "{b:02x}");
    }
    let mut diff = Vec::new();
    for (a, line) in g["cp932_2"].as_object().unwrap() {
        let a = u8::from_str_radix(a, 16).unwrap();
        for (b, want) in line.as_str().unwrap().chars().enumerate() {
            let got = cp932::decode_two(a, b as u8).unwrap_or('\u{fffd}');
            if got != want { diff.push(format!("{a:02x}{b:02x} {got}/{want}")); }
        }
    }
    assert!(diff.is_empty(), "decode {} {:?}", diff.len(), &diff[..diff.len().min(40)]);
    let all: String = (0..0x10000u32).map(|c| char::from_u32(c).and_then(cp932::encode_char).map_or("-".into(), |b| b.iter().map(|x| format!("{x:02x}")).collect::<String>())).collect();
    let hash: String = sha2::Sha256::digest(all.as_bytes()).iter().map(|b| format!("{b:02x}")).collect();
    assert_eq!(hash, g["cp932_enc_sha256"], "encode");
}

#[test]
fn access_dump_and_numbers() {
    for c in golden("dumps.json").as_array().unwrap() {
        match access::parse_dump(c[0].as_str().unwrap(), "src") {
            Ok(t) => assert_eq!(json!({"f": t.fields, "t": t.types, "r": t.rows, "c": t.count, "w": t.warnings}), c[1]),
            Err(e) => assert_eq!(json!([e.stage, e.number, e.description, e.source]), c[2]),
        }
    }
    for c in golden("floats.json").as_array().unwrap() {
        let h = c[0].as_str().unwrap(); // 0x1.8p+0 の形
        let neg = h.starts_with('-');
        let (m, e) = h.trim_start_matches('-').trim_start_matches("0x").split_once('p').unwrap();
        let (i, f) = m.split_once('.').unwrap_or((m, ""));
        let mant = u64::from_str_radix(&format!("{i}{f}"), 16).unwrap() as f64;
        let e = e.parse::<i32>().unwrap() - 4 * f.len() as i32;
        let v = (mant * 2f64.powi(e / 2)) * 2f64.powi(e - e / 2) * if neg { -1.0 } else { 1.0 };
        assert_eq!(sqlite::to_text(rusqlite::types::ValueRef::Real(v), false).unwrap().unwrap(), c[1], "{h}");
    }
}

struct Fake(std::sync::Arc<std::sync::Mutex<(f64, f64)>>);
impl Clock for Fake {
    fn wall(&self) -> f64 { self.0.lock().unwrap().0 }
    fn mono(&self) -> f64 { self.0.lock().unwrap().1 }
}

#[test]
fn monitor_traces() {
    let day = regex::Regex::new(r"\d{4}/\d\d/\d\d \d\d:\d\d:\d\d").unwrap();
    let hms = regex::Regex::new(r"\d\d:\d\d:\d\d").unwrap();
    let mask = |v: &Value| hms.replace_all(&day.replace_all(&pyjson::dumps(v), "<t>"), "<hms>").into_owned();
    for (k, tr) in golden("monitor.json").as_array().unwrap().iter().enumerate() {
        let mut cfg = MonitorConfig::default();
        let o = &tr["cfg"];
        let n = |key: &str, d: i64| o[key].as_i64().unwrap_or(d);
        cfg.silent_client_hold_sec = n("silent_client_hold_sec", cfg.silent_client_hold_sec);
        cfg.background_timeout_sec = n("background_timeout_sec", cfg.background_timeout_sec);
        cfg.lost_client_retention_sec = n("lost_client_retention_sec", cfg.lost_client_retention_sec);
        cfg.auto_exit_enabled = o["auto_exit_enabled"].as_bool().unwrap_or(true);
        let t = std::sync::Arc::new(std::sync::Mutex::new((1767225600.0, 1000.0)));
        let jobs = std::sync::Arc::new(Jobs::default());
        let m = Monitor::new(cfg, jobs.clone(), coil_core::logout::Log::none(), Box::new(Fake(t.clone())));
        let mut exits = Vec::new();
        let mut job = None;
        let pass = |w: f64, mo: f64| { let mut x = t.lock().unwrap(); x.0 += w; x.1 += mo; };
        for (i, st) in tr["steps"].as_array().unwrap().iter().enumerate() {
            let a = &st[0];
            let s = |i: usize| a[i].as_str().unwrap_or("");
            let mut tick = || { let (d, w) = m.tick(); exits.extend(w); d };
            let r = match s(0) {
                "tick" => { pass(5.0, 5.0); tick() }
                "long" => { let mut d = Value::Null; for _ in 0..a[1].as_i64().unwrap() { pass(5.0, 5.0); d = tick(); } d }
                "sleep" => { let d = a[1].as_f64().unwrap(); pass(d, if a[2] == true { d } else { 0.0 }); tick() }
                "jump" => { pass(a[1].as_f64().unwrap(), 0.0); Value::Null }
                "job" => { if job.is_some() { job = None } else { job = Some(jobs.track("試験")) } json!(jobs.count()) }
                "register" => m.register(s(1), "/", s(2) == "hidden"),
                "heartbeat" => m.heartbeat(s(1), "/x", s(2) == "hidden", if s(3) == "timer" { "" } else { s(3) }),
                _ => {
                    let mut d = Map::new();
                    if !a[4].is_null() { d.insert("gap_ms".into(), a[4].clone()); }
                    m.signal(s(1), s(2), s(3), "/", &d)
                }
            };
            assert_eq!(mask(&r), st[1], "trace {k} step {i} {a}");
            if let Some(want) = st[2].as_str() {
                let mut v = m.status();
                v["jobs"] = json!(v["jobs"].as_array().unwrap().len());
                assert_eq!(mask(&v), want, "trace {k} step {i} status");
            }
        }
        drop(job);
        assert_eq!(json!(exits), tr["exits"], "trace {k}");
    }
}

fn env_dir() -> tempfile::TempDir {
    let d = tempfile::tempdir().unwrap();
    std::env::set_var("APP_CONFIG_DIR", d.path());
    d
}

#[test]
fn settings_files() {
    let _env = ENV.lock().unwrap_or_else(|e| e.into_inner());
    let d = env_dir();
    let g = golden("settings.json");
    // 待ち受けの番号などは使わなくなったので読まない
    let unused = ["app_id", "version", "host", "port", "port_fallback_count", "startup_timeout_sec"];
    for c in g["cases"].as_array().unwrap() {
        let file = c[0].as_str().unwrap();
        let p = d.path().join(format!("{file}.json"));
        let _ = std::fs::remove_file(&p);
        if !c[1].is_null() { std::fs::write(&p, b64(&c[1])).unwrap(); }
        let got: Result<Value, String> = match file {
            "app_config" => config::load_app().map(|s| json!({"app_name": s.app_name, "log_level": s.log_level, "log_tool_id": s.log_tool_id, "log_output_dir": s.log_output_dir,
                "log_retention_days": s.log_retention_days, "log_shared_retry_sec": s.log_shared_retry_sec, "monitor": {
                    "heartbeat_interval_sec": s.monitor.heartbeat_interval_sec, "hidden_heartbeat_interval_sec": s.monitor.hidden_heartbeat_interval_sec, "foreground_timeout_sec": s.monitor.foreground_timeout_sec,
                    "background_timeout_sec": s.monitor.background_timeout_sec, "auto_exit_enabled": s.monitor.auto_exit_enabled, "auto_exit_idle_minutes": s.monitor.auto_exit_idle_minutes, "resume_grace_sec": s.monitor.resume_grace_sec,
                    "sleep_gap_threshold_sec": s.monitor.sleep_gap_threshold_sec, "watchdog_interval_sec": s.monitor.watchdog_interval_sec, "lost_client_retention_sec": s.monitor.lost_client_retention_sec, "silent_client_hold_sec": s.monitor.silent_client_hold_sec}})),
            "coilmaster" => config::load_coil().map(|s| json!({"data_source": s.data_source, "db_folder": s.db_folder, "db_file": s.db_file, "table_name": s.table_name, "provider": s.provider, "target_url": s.target_url, "filter_nos": s.filter_nos,
                "cscript_paths": s.cscript_paths, "cscript_timeout_sec": s.cscript_timeout_sec, "lb1_index_mode": s.lb1_index_mode, "search_fields": s.search_fields, "data_cache_minutes": s.data_cache_minutes,
                "sqlite_busy_timeout_sec": s.sqlite_busy_timeout_sec, "sqlite_retries": s.sqlite_retries, "sqlite_retry_wait_sec": s.sqlite_retry_wait_sec, "freshness_check_sec": s.freshness_check_sec,
                "db_path": s.db_path(), "label": s.source_label(), "ext": s.allowed_extensions()})),
            "vba_compat" => config::load_compat().map(|s| json!({"text_engine": s.text_engine, "locale": s.locale, "instr_mode": s.instr_mode, "strconv_mode": s.strconv_mode, "trim_chars": s.trim_chars, "dict_mode": s.dict_mode})),
            _ => config::load_maint().map(|s| json!({"output_dir": s.output_dir, "preview_rows": s.preview_rows, "max_upload_mb": s.max_upload_mb, "duplicate_compare": s.duplicate_compare, "duplicate_scope": s.duplicate_scope, "narrow_mode": s.narrow_mode, "sessions_max": s.sessions_max})),
        }.map_err(|e| e.message);
        let raw = if c[1].is_null() { String::new() } else { String::from_utf8_lossy(&b64(&c[1])).into_owned() };
        match (got, c[3].as_str()) {
            (Ok(v), None) => {
                let mut want = c[2].clone();
                let w = want.as_object_mut().unwrap();
                for k in unused.iter().chain(&["extra"]) { w.remove(*k); }
                assert_eq!(v, want, "{file} {raw}");
            }
            (Err(e), Some(w)) => {
                // JSON の書き誤りの説明は、行と列まで同じ(その後ろの英語の説明は付けない)
                let cut = |s: &str| if s.starts_with("JSONの形式") { "JSONの形式".to_string() } else { s.to_string() };
                assert_eq!(cut(&e), cut(w), "{file} {raw}");
            }
            (Ok(_), Some(w)) => assert!(file == "app_config" && (w.contains("app_id") || w.contains("port") || w.contains("host")), "{file} {raw}: {w}"),
            (Err(e), None) => panic!("{file} {raw}: {e}"),
        }
    }
    let p = d.path().join("u.json");
    for c in g["update"].as_array().unwrap() {
        std::fs::write(&p, b64(&c[0])).unwrap();
        match settings_file::update_json(&p, c[1].as_object().unwrap(), &d.path().join("bk"), c[2].as_object()) {
            Ok(b) => {
                assert_eq!(std::fs::read_to_string(&p).unwrap(), c[3]);
                assert_eq!(std::fs::read(b).unwrap(), b64(&c[0]));
            }
            Err(settings_file::SaveError::Conflict(k)) => assert_eq!(json!({"conflict": k}), c[3]),
            Err(e) => panic!("{e:?}"),
        }
        assert!(!d.path().join("u.json.lock").exists());
    }
}

// ---------------------------------------------------------------------- 画面と API を通しで
use coil_core::app::Paths;
use coil_core::logout::Output;
use coil_core::router::{self, Transport};
use coil_core::services::{Configs, Services};
/// 環境変数を使う試験は 1 つずつ
static ENV: std::sync::Mutex<()> = std::sync::Mutex::new(());
const PORT: u16 = 45678;

struct Run {
    dir: tempfile::TempDir,
    root: String,
    svc: std::sync::Arc<Services>,
    masks: Vec<(regex::Regex, &'static str)>,
}

fn make_db(dir: &Path) {
    let t = access::parse_dump(&std::fs::read_to_string(Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/golden/sample.tsv")).unwrap(), "").unwrap();
    let con = rusqlite::Connection::open(dir.join("見本.sqlite3")).unwrap();
    let cols: Vec<String> = t.fields.iter().map(|f| format!("\"{f}\"")).collect();
    con.execute_batch(&format!("CREATE TABLE \"コイル包装仕様マスタ\" ({}); CREATE TABLE \"型\" (a INTEGER, b REAL, c TEXT, 更新日付 DATETIME, e BLOB, \"x\"\"y\" NUMERIC, f TIMESTAMP);
        INSERT INTO \"型\" VALUES (1, 1.5, NULL, '2023-04-01 13:05:00', x'00ff', 3.0, '2024-01-05'), (-7, 1e16, 'ＡＢ', '2023-04-01T03:05', NULL, 1e300, '2024-01-05 00:00:00'),
        (4611686018427387904, 0.1, '', '2014/11/18 14:09:34', x'', 1e-7, '2024-01-05 01:02:03.456'), (0, 123456789012345678.0, 'x', '2023-04-01 1:05', NULL, 12.0, NULL);", cols.join(","))).unwrap();
    let q = format!("INSERT INTO \"コイル包装仕様マスタ\" VALUES ({})", vec!["?"; cols.len()].join(","));
    for r in &t.rows {
        con.execute(&q, rusqlite::params_from_iter(r)).unwrap();
    }
}

impl Run {
    fn new(source: &str) -> Run {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().display().to_string();
        let cfg = dir.path().join("config");
        std::fs::create_dir_all(&cfg).unwrap();
        let repo = Path::new(env!("CARGO_MANIFEST_DIR")).join("..");
        for n in ["app_config", "maintenance", "vba_compat", "coilmaster"] {
            std::fs::copy(repo.join("config").join(format!("{n}.json")), cfg.join(format!("{n}.json"))).unwrap();
        }
        make_db(dir.path());
        std::fs::copy(Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/golden/sample.tsv"), dir.path().join("sample.tsv")).unwrap();
        std::env::set_var("APP_CONFIG_DIR", &cfg);
        std::env::set_var("COMPUTERNAME", "TESTPC");
        std::env::set_var("USERNAME", "tester");
        edit(&cfg.join("vba_compat.json"), &json!({"text_engine": "fallback"}));
        edit(&cfg.join("coilmaster.json"), &json!({
            "data_source": source, "db_folder": format!("{root}/"), "db_file": "見本.sqlite3", "dump_file": dir.path().join("sample.tsv").display().to_string(),
            "target_url": "http://example.invalid/#!/x?mode=1", "filter_nos": "9a0007,9A0014, 9a9999 ,９a0021,,9b0009,9c0000,9A0035", "sqlite": {"busy_timeout_sec": 0.1, "retries": 1, "retry_wait_sec": 0.1},
        }));
        let paths = Paths::at(dir.path().join("local")).ensure();
        let c = Configs::load().unwrap();
        let out = Output::from_config(&c.app, &paths.logs);
        let svc = Services::new(c, "browser", paths, out).unwrap();
        svc.port.store(PORT, std::sync::atomic::Ordering::SeqCst);
        let m = |a: &str, b| (regex::Regex::new(a).unwrap(), b);
        let masks = vec![
            m(r"\b[0-9a-f]{32}\b", "<hex32>"), m(r"\b[0-9a-f]{16}\b", "<hex16>"),
            m(r#""(loaded_at|at|today|last_seen|background_since|updated|started_at|date)": "[^"]*""#, r#""$1": "<t>""#),
            m(r#""(read_ms|silence_sec|idle_sec|grace_remaining_sec|pid|port|size|mtime|elapsed_sec)": [0-9.]+"#, r#""$1": 0"#),
            m(r#", "mode": "browser""#, ""),
            m(r#"(&quot;|")version(&quot;|"): (&quot;|")[^"&]*(&quot;|")"#, r"${1}version${2}: ${3}<v>${4}"),
            m(r"_\d{8}_\d{6}", "_<ts>"), m(r"_\d{8}\.", "_<day>."), m(r#""\d\d:\d\d:\d\d "#, "\"<hms> "), m(r#""app_root": "[^"]*""#, r#""app_root": "<root>""#),
        ];
        Run { dir, root, svc, masks }
    }
    fn norm(&self, text: &str) -> String {
        // JSON の中(\\)、JSON の中に写したログの行(\\\\)、そのまま、の順に置き換える
        let mut t = text.to_string();
        for n in [4, 2, 1] {
            t = t.replace(&self.root.replace('\\', &"\\".repeat(n)), "<TMP>");
        }
        t = t.replace(&format!("127.0.0.1:{PORT}"), "<HOST>");
        for (re, to) in &self.masks {
            t = re.replace_all(&t, *to).into_owned();
        }
        t
    }
    fn path(&self, rel: &str) -> PathBuf {
        self.dir.path().join(rel)
    }
}

fn edit(p: &Path, changes: &Value) {
    let mut v: Value = serde_json::from_slice(&std::fs::read(p).unwrap()).unwrap();
    v.as_object_mut().unwrap().extend(changes.as_object().unwrap().clone());
    std::fs::write(p, serde_json::to_string_pretty(&v).unwrap() + "\n").unwrap();
}

/// 同じ秒の 2 つ目からの保存に付く番号(_2, _3)は、秒の変わり目に当たるかで変わる(番号の付き方は別の試験で見る)
fn no_serial(text: &str) -> String {
    regex::Regex::new(r"_<ts>_\d+\.").unwrap().replace_all(text, "_<ts>.").into_owned()
}

/// Windows ではパスの区切りが違うので、一時フォルダより後の / と \ を、見本の側も同じようにそろえる
fn slash(text: &str) -> String {
    if !cfg!(windows) {
        return text.into();
    }
    let sep = regex::Regex::new(r"[\\/]+").unwrap();
    regex::Regex::new(r#"<TMP>[^"]*"#).unwrap().replace_all(text, |c: &regex::Captures| sep.replace_all(&c[0], "/").into_owned()).into_owned()
}

/// 前の版と、わざと変えたところ(docs/Rust移行台帳.md の「変えたところ」)
fn ledger(step: &Value, want: &str) -> String {
    let path = step["path"].as_str().unwrap_or("");
    let mut w = want.to_string();
    if path == "/api/shutdown" { w = w.replace("stop.bat", "画面からの停止"); }
    w
}

fn log_reply(text: &str) -> Value {
    let day = regex::Regex::new(r"\d{4}/\d\d/\d\d \d\d:\d\d:\d\d").unwrap();
    let hms = regex::Regex::new(r"('at': ')\d\d:\d\d:\d\d").unwrap();
    let rec = regex::Regex::new(r#""(ts|version|pid|read_ms)": ("[^"]*"|\d+)"#).unwrap();
    let pid = regex::Regex::new(r"pid=\d+").unwrap();
    let mut v: Value = serde_json::from_str(&pid.replace_all(&day.replace_all(&hms.replace_all(text, "$1<t>"), "<t>"), "pid=0")).unwrap();
    for k in ["hits", "files"] {
        if let Some(a) = v[k].as_array_mut() {
            // 一時フォルダの名前は毎回変わるので、探した文字がそこに当たった行は比べない
            a.retain(|f| !f["line"].as_str().unwrap_or("").contains("<TMP>"));
            for f in a.iter_mut().filter(|f| f["line"].is_string()) {
                f["line"] = json!(rec.replace_all(f["line"].as_str().unwrap(), "\"$1\": 0"));
            }
            a.sort_by_key(|f| f["name"].to_string() + &f["file"].to_string()); }
    }
    v
}

fn replay(source: &str) {
    let _env = ENV.lock().unwrap_or_else(|e| e.into_inner());
    let r = Run::new(source);
    let mut vars: Vec<(String, String)> = Vec::new();
    let mut bad: Vec<String> = Vec::new();
    let mut same = |got: &str, want: &str, at: &str| {
        let (g, w) = (slash(&no_serial(got)), slash(&no_serial(want)));
        if g != w {
            let k = g.chars().zip(w.chars()).take_while(|(a, b)| a == b).count().saturating_sub(40);
            let cut = |t: &str| t.chars().skip(k).take(240).collect::<String>();
            bad.push(format!("{at}\n  いま: {}\n  見本: {}", cut(&g), cut(&w)));
        }
    };
    for (i, st) in golden(&format!("http_{source}.json")).as_array().unwrap().iter().enumerate() {
        let s = |k: &str| st[k].as_str().unwrap_or("");
        match s("do") {
            "http" => {
                let mut target = s("path").to_string();
                for (k, v) in &vars { target = target.replace(&format!("{{{{{k}}}}}"), v); }
                let json_root = r.root.replace('\\', "\\\\");
                let body = st["raw"].as_str().map(|b| b.replace("{{tmp}}", &json_root)).unwrap_or_default();
                let mut headers = vec![("Host".to_string(), format!("127.0.0.1:{PORT}"))];
                for (k, v) in st["headers"].as_object().unwrap() {
                    headers.retain(|(h, _)| h != k);
                    headers.push((k.clone(), v.as_str().unwrap().replace("{{port}}", &PORT.to_string())));
                }
                let a = router::handle(&r.svc, &router::Request { method: s("method"), target: &target, headers: &headers, body: body.as_bytes(), transport: Transport::Http(PORT) });
                let text = String::from_utf8(a.body).unwrap();
                for (k, key) in st["keep"].as_object().unwrap() {
                    let v: Value = serde_json::from_str(&text).unwrap();
                    let id = v[key.as_str().unwrap()].as_str().or(v["info"][key.as_str().unwrap()].as_str()).unwrap().to_string();
                    vars.retain(|(n, _)| n != k);
                    vars.push((k.clone(), id));
                }
                let at = format!("{source} {i} {} {target} {}", s("method"), &body.chars().take(200).collect::<String>());
                same(&a.status.to_string(), &st["status"].to_string(), &at);
                let mut want = ledger(st, s("reply"));
                if cfg!(windows) && target == "/api/system/clipboard" && want == r#"{"ok": false}"# {
                    want = r#"{"ok": true}"#.into(); // 見本は Linux で取った。Windows ではクリップボードに書ける
                }
                if s("method") != "HEAD" && !want.is_empty() {
                    if target.starts_with("/api/system/logs") {
                        // 行の時刻と pid、同じ瞬間に書いたファイルの並びは、取るたびに変わる
                        let (a, b) = (serde_json::to_string_pretty(&log_reply(&r.norm(&text))).unwrap(), serde_json::to_string_pretty(&log_reply(&want)).unwrap());
                        for (x, y) in a.lines().zip(b.lines()) { same(x, y, &at); }
                        same(&a.lines().count().to_string(), &b.lines().count().to_string(), &format!("{at} 行数"));
                    } else {
                        same(&r.norm(&text), &want, &at);
                    }
                }
                let got: Map<String, Value> = a.headers.iter().map(|(k, v)| (k.to_string(), json!(v))).collect();
                same(&Value::Object(got).to_string(), &st["reply_headers"].to_string(), &format!("{at} ヘッダー"));
            }
            "sql" => { rusqlite::Connection::open(r.path("見本.sqlite3")).unwrap().execute_batch(s("sql")).unwrap(); }
            "write" => { std::fs::create_dir_all(r.path(s("rel")).parent().unwrap()).unwrap(); std::fs::write(r.path(s("rel")), s("text")).unwrap(); }
            "config" => edit(&r.path("config/coilmaster.json"), &st["changes"]),
            "file" => same(&r.norm(&std::fs::read_to_string(r.path(s("rel"))).unwrap()), s("text"), &format!("{source} {i} {}", s("rel"))),
            "saved" => {
                let mut files: Vec<Value> = std::fs::read_dir(r.path("local/work/output")).unwrap().flatten()
                    .map(|e| json!([regex::Regex::new(r"_\d{8}_\d{6}(_\d+)?").unwrap().replace_all(&e.file_name().to_string_lossy(), "_<ts>"), base64::engine::general_purpose::STANDARD.encode(std::fs::read(e.path()).unwrap())])).collect();
                files.sort_by_key(|f| f.to_string());
                let mut want: Vec<Value> = st["files"].as_array().unwrap().iter().map(|f| json!([no_serial(f[0].as_str().unwrap()), f[1]])).collect();
                want.sort_by_key(|f| f.to_string());
                same(&json!(files).to_string(), &json!(want).to_string(), &format!("{source} {i} 保存したファイル"));
            }
            "logs" => {
                r.svc.out.flush(std::time::Duration::from_secs(5));
                let kind = if s("kind").is_empty() { String::new() } else { format!("{}_", s("kind")) };
                let text: String = std::fs::read_dir(r.path("local/logs/coilspec")).unwrap().flatten()
                    .filter(|e| regex::Regex::new(&format!(r"^coilspec_{kind}TESTPC_\d{{8}}\.{}$", s("ext"))).unwrap().is_match(&e.file_name().to_string_lossy()))
                    .map(|e| std::fs::read_to_string(e.path()).unwrap()).collect();
                let line = regex::Regex::new(r"^[^|]*\| (\S+) +\| pid=\d+ \| (\w+) \| ").unwrap();
                let n = regex::Regex::new(r"\d+ ms|\d\d\d\d/\d\d/\d\d \d\d:\d\d:\d\d|\b\d\d:\d\d:\d\d\b").unwrap();
                let ts = regex::Regex::new(r#""ts": "[^"]*""#).unwrap();
                // 納入先名などが入りうる値は、ログに文字数だけを残す(変えたところ)
                let value = regex::Regex::new(r"^(INFO\|app\|  \[[^\]]+\]=).*$").unwrap();
                let kw = regex::Regex::new(r"kw=.* 件数=").unwrap();
                let hide = |x: &str| if x.contains("[包装仕様書№]=") { x.to_string() } else { kw.replace(&value.replace(x, "$1"), "kw= 件数=").into_owned() };
                let tidy = |x: &str| hide(&n.replace_all(&ts.replace(&r.norm(x), "\"ts\": \"<t>\""), "<n>"));
                let got: Vec<String> = text.lines().map(|x| tidy(&line.replace(x, "$1|$2|"))).filter(|x| !x.is_empty()).collect();
                // 詳細の値に改行があると、前の版のログは複数行に分かれていた
                let known = regex::Regex::new(r"^(INFO|WARNING|ERROR|\{)").unwrap();
                let want: Vec<String> = strings(&st["lines"]).iter().map(|x| hide(&n.replace_all(x, "<n>"))).filter(|x| known.is_match(x))
                    .map(|x| if cfg!(windows) { x.replace("[CopyToClipboard] サーバー側コピー 失敗", "[CopyToClipboard] サーバー側コピー 成功") } else { x }).collect();
                for (g, w) in got.iter().zip(&want) { same(g, w, &format!("{source} {i} ログ")); }
                same(&got.len().to_string(), &want.len().to_string(), &format!("{source} {i} ログの行数"));
            }
            other => panic!("{other}"),
        }
    }
    r.svc.out.close();
    assert!(bad.is_empty(), "{} か所\n{}", bad.len(), bad.join("\n"));
}

#[test]
fn whole_flow_sqlite() { replay("sqlite"); }
#[test]
fn whole_flow_dump_file() { replay("dump_file"); }

#[test]
fn saved_names_do_not_overwrite() {
    let d = tempfile::tempdir().unwrap();
    let rows = vec![vec!["a".to_string()]];
    let names: std::collections::HashSet<PathBuf> = (0..5).map(|_| csvio::save(&rows, d.path(), "x.csv", "cp932").unwrap().0).collect();
    assert_eq!(names.len(), 5);
}

#[test]
fn verify_tool_reports() {
    use coil_core::{logout::Log, table::{Reader, Source}, verify};
    let _env = ENV.lock().unwrap_or_else(|e| e.into_inner());
    let base = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/golden");
    let cfg = env_dir();
    let p = base.join("sample.tsv").display().to_string();
    std::fs::write(cfg.path().join("coilmaster.json"), json!({"data_source": "dump_file", "dump_file": p, "db_folder": "x\\", "db_file": "y.db", "table_name": "コイル包装仕様マスタ",
        "target_url": "http://example.invalid/", "filter_nos": "9a0007,9A0014, 9a9999 ,９a0021,,9b0009,9c0000,9A0035"}).to_string()).unwrap();
    std::fs::write(cfg.path().join("maintenance.json"), "{}").unwrap();
    std::fs::write(cfg.path().join("vba_compat.json"), json!({"text_engine": "fallback", "instr_mode": "window"}).to_string()).unwrap();
    let (coil, compat, maint) = (config::load_coil().unwrap(), config::load_compat().unwrap(), config::load_maint().unwrap());
    let ng = tempfile::tempdir().unwrap();
    for d in ["verify", "verify_ng"] {
        for f in std::fs::read_dir(base.join(d)).unwrap().flatten() { std::fs::copy(f.path(), ng.path().join(f.file_name())).unwrap(); }
    }
    let empty = tempfile::tempdir().unwrap();
    for (dir, want) in [(base.join("verify"), "verify_ok.txt"), (ng.path().into(), "verify_ng.txt"), (empty.path().into(), "verify_empty.txt")] {
        let reader = Reader::new(Source::from_settings(&coil, &Paths::at(cfg.path().into()), &Log::none()), 0.0, Log::none());
        let r = verify::run(&dir, 5, &coil, &compat, &maint, &reader).unwrap();
        let got = regex::Regex::new("照合日時  : .*").unwrap().replace(&r.render("<DIR>"), "照合日時  : <t>").into_owned() + &format!("\n合否={}\n", if r.passed() { "True" } else { "False" });
        let want = std::fs::read_to_string(base.join(want)).unwrap().replace("Python", "EXE");
        for (g, w) in got.lines().zip(want.lines()) { assert_eq!(g, w); }
        assert_eq!(got.lines().count(), want.lines().count());
    }
}
