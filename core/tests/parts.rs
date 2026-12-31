//! ログの置き場所の決まり、SQLite の読み方(ほかの PC と同時に使うとき)、Windows だけの部品
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use coil_core::config::CoilSettings;
use coil_core::logout::{read_text, Destination, Log, Output};
use coil_core::table::{Reader, Source};
use coil_core::{app, sqlite};
use serde_json::{json, Value};

const PC: &str = "TEST-PC-1";
fn day() -> String { app::stamp("%Y%m%d") }
fn names(d: &Path) -> Vec<String> {
    let mut v: Vec<String> = std::fs::read_dir(d).into_iter().flatten().flatten().map(|e| e.file_name().to_string_lossy().into_owned()).collect();
    v.sort();
    v
}
struct Dirs { _t: tempfile::TempDir, share: PathBuf, local: PathBuf }
fn dirs() -> Dirs {
    let t = tempfile::tempdir().unwrap();
    let (share, local) = (t.path().join("share"), t.path().join("local/logs"));
    std::fs::create_dir(&share).unwrap();
    Dirs { _t: t, share, local }
}
fn dest(out: &Path, local: &Path, retry: f64) -> Destination { Destination::new("coilspec", &out.display().to_string(), local, retry, PC) }
const LIMIT: Duration = Duration::from_secs(5);

#[test]
fn log_names_and_place() {
    let d = dirs();
    let o = Output::new(dest(&d.share, &d.local, 60.0), 90, "INFO");
    for n in ["app", "server", "monitor", "launcher", "stop"] { o.logger(n).info("テスト"); }
    o.record("マスタ読込", true, "", json!({"rows": 187}));
    assert!(o.flush(LIMIT));
    assert_eq!(names(&d.share), ["coilspec"]); // 出力パスの直下には置かない
    let mut want: Vec<String> = ["", "サーバー_", "接続監視_", "起動_", "停止_"].iter().map(|k| format!("coilspec_{k}{PC}_{}.log", day())).collect();
    want.push(format!("coilspec_記録_{PC}_{}.jsonl", day()));
    want.sort();
    assert_eq!(names(&d.share.join("coilspec")), want);
    assert!(!d.local.exists());
    let v: Value = serde_json::from_slice(&std::fs::read(d.share.join(format!("coilspec/coilspec_記録_{PC}_{}.jsonl", day()))).unwrap()).unwrap();
    assert_eq!((v["event"].as_str(), v["tool"].as_str(), v["pc"].as_str(), v["detail"]["rows"].as_i64()), (Some("マスタ読込"), Some("coilspec"), Some(PC), Some(187)));
}

#[test]
fn log_falls_back_and_returns() {
    let d = dirs();
    let gone = d.share.join("無い");
    let x = dest(&gone, &d.local, 0.2);
    assert_eq!(x.append("", "log", &day(), "1\n"), "local");
    assert_eq!(x.append("", "log", &day(), "2\n"), "local");
    assert!(!gone.exists()); // 出力パスは作らない
    let text = std::fs::read_to_string(d.local.join(format!("coilspec/coilspec_{PC}_{}.log", day()))).unwrap();
    assert_eq!(text.matches("出力パスに書けない").count(), 1);
    assert!(text.ends_with("1\n2\n"));
    std::fs::create_dir(&gone).unwrap();
    std::thread::sleep(Duration::from_millis(250));
    assert_eq!(x.append("", "log", &day(), "3\n"), "shared");
    // どこにも書けなくても落ちない
    let file = d.share.join("ふつうのファイル");
    std::fs::write(&file, "").unwrap();
    assert_eq!(dest(Path::new(""), &file, 60.0).append("", "log", &day(), "x\n"), "");
}

#[test]
fn log_cleanup_only_own_tool_and_pc() {
    let d = dirs();
    let dir = d.share.join("coilspec");
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::create_dir_all(&d.local).unwrap();
    let old = [format!("coilspec_{PC}_20200101.log"), format!("coilspec_サーバー_{PC}_20200101.log"), format!("coilspec_記録_{PC}_20200101.jsonl")];
    let keep = [format!("coilspec_{PC}_{}.log", day()), "coilspec_OTHER-PC_20200101.log".into(), format!("other_{PC}_20200101.log"), format!("coilspec_{PC}_20200101.txt"), "memo.log".into()];
    for n in old.iter().chain(&keep) { std::fs::write(dir.join(n), "x").unwrap(); }
    std::fs::write(d.local.join("app.log"), "前の行").unwrap();
    std::fs::write(d.local.join("other_tool.log"), "x").unwrap();
    let x = dest(&d.share, &d.local, 60.0);
    let list = x.list();
    assert!(list.iter().any(|f| f.place == "legacy" && f.name == "app.log"));
    assert!(!list.iter().any(|f| f.name.starts_with("other") || f.name == "memo.log"));
    assert!(x.cleanup(0).is_empty());
    assert_eq!(x.cleanup(90).len(), 3);
    let mut keep = keep.to_vec();
    keep.sort();
    assert_eq!(names(&dir), keep);
    assert_eq!(std::fs::read_to_string(d.local.join("app.log")).unwrap(), "前の行"); // 前のログは消さない・書かない
}

#[test]
fn log_reading() {
    let d = dirs();
    let p = d.share.join("a.log");
    let u: Vec<u8> = "\u{feff}起動\r\n次".encode_utf16().flat_map(u16::to_le_bytes).collect();
    std::fs::write(&p, u).unwrap();
    assert_eq!(read_text(&p, 1000).unwrap(), "起動\r\n次");
    std::fs::write(&p, "一行目\n二行目\n三行目\n").unwrap();
    assert_eq!(read_text(&p, 15).unwrap(), "三行目\n");
}

fn settings(json: Value) -> CoilSettings {
    // 設定の読み方はほかの試験と同じ道を通す
    static LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());
    let _l = LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let d = tempfile::tempdir().unwrap();
    std::fs::write(d.path().join("coilmaster.json"), json.to_string()).unwrap();
    std::env::set_var("APP_CONFIG_DIR", d.path());
    coil_core::config::load_coil().unwrap()
}
fn sqlite_settings() -> CoilSettings {
    settings(json!({"data_source": "sqlite", "db_folder": "x\\", "db_file": "x.db", "table_name": "表", "target_url": "http://example.invalid/", "filter_nos": "a",
        "sqlite": {"busy_timeout_sec": 0.1, "retries": 1, "retry_wait_sec": 0.1}}))
}
fn db(dir: &Path) -> (PathBuf, rusqlite::Connection) {
    let p = dir.join("見本 #1%20?.sqlite3");
    let p = if cfg!(windows) { dir.join("見本 #1%20.sqlite3") } else { p };
    let c = rusqlite::Connection::open(&p).unwrap();
    c.execute_batch("CREATE TABLE 表 (a, b); INSERT INTO 表 VALUES ('1','あ'),('2',NULL)").unwrap();
    (p, c)
}

#[test]
fn sqlite_is_read_only_and_leaves_nothing() {
    let d = tempfile::tempdir().unwrap();
    let (p, c) = db(d.path());
    drop(c);
    let before = std::fs::read(&p).unwrap();
    let r = sqlite::Reader::new(&sqlite_settings(), Log::none());
    let t = r.read(&p.display().to_string(), "表").unwrap();
    assert_eq!(t.rows, [[Some("1".to_string()), Some("あ".into())], [Some("2".into()), None]]);
    assert_eq!(std::fs::read(&p).unwrap(), before);
    assert_eq!(names(d.path()).len(), 1);
    assert!(sqlite::open(&p.display().to_string(), Duration::from_secs(1)).unwrap().execute_batch("DELETE FROM 表").is_err());
    std::fs::remove_file(&p).unwrap(); // 開いたままにしていない
}

#[test]
fn sqlite_with_other_writers() {
    let d = tempfile::tempdir().unwrap();
    let (p, c) = db(d.path());
    let path = p.display().to_string();
    let r = sqlite::Reader::new(&sqlite_settings(), Log::none());
    c.execute_batch("BEGIN IMMEDIATE; INSERT INTO 表 VALUES ('3','x')").unwrap();
    assert_eq!(r.read(&path, "表").unwrap().rows.len(), 2); // 書き込みの途中は、確定した分だけ
    c.execute_batch("ROLLBACK; BEGIN EXCLUSIVE").unwrap();
    let e = r.read(&path, "表").unwrap_err();
    assert!(e.description.contains("他の PC が書き込み中"), "{}", e.description);
    let t = std::thread::spawn(move || { std::thread::sleep(Duration::from_millis(150)); c.execute_batch("COMMIT").unwrap(); c });
    assert_eq!(r.read(&path, "表").unwrap().rows.len(), 2); // 待てば読める
    let c = t.join().unwrap();
    c.execute_batch("INSERT INTO 表 VALUES ('4','y')").unwrap(); // 読んだあと、書き込みを妨げない
    c.query_row("PRAGMA journal_mode=WAL", [], |_| Ok(())).unwrap();
    let t = r.read(&path, "表").unwrap();
    assert!(t.journal_mode == "wal" && t.warnings[0].contains("WAL"));
}

#[test]
fn cache_follows_updates() {
    let d = tempfile::tempdir().unwrap();
    let (p, c) = db(d.path());
    let path = p.display().to_string();
    let s = sqlite_settings();
    let r = Reader::new(Source::from_settings(&s, &app::Paths::at(d.path().into()), &Log::none()), 10.0, Log::none());
    let hit = || r.last_hit.load(std::sync::atomic::Ordering::SeqCst);
    let t = r.read(&path, "表", false).unwrap();
    assert!(!hit());
    r.read(&path, "表", false).unwrap();
    assert!(hit());
    r.read(&path, "表", true).unwrap();
    assert!(!hit());
    assert_eq!(r.is_changed(&path, t.signature), Some(false));
    c.execute_batch("UPDATE 表 SET b='い' WHERE a='1'").unwrap(); // 大きさは同じ
    assert_eq!(r.is_changed(&path, t.signature), Some(true));
    assert_eq!(r.read(&path, "表", false).unwrap().rows[0][1].as_deref(), Some("い"));
    assert!(!hit());
}

#[test]
fn slow_share_does_not_block() {
    let at = Instant::now();
    assert!(coil_core::table::with_timeout(Duration::from_millis(100), || std::thread::sleep(Duration::from_secs(3))).is_none());
    assert!(at.elapsed() < Duration::from_secs(1));
}

/// 比較・検索・半角化が、前の版が Windows で出した答え(tests/golden/nls.json)と同じか
#[cfg(windows)]
#[test]
fn windows_text_engine_matches_previous_version() {
    use coil_core::{config::CompatSettings, vba::Engine};
    use std::cmp::Ordering;
    let g: Value = serde_json::from_slice(&std::fs::read(Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/golden/nls.json")).unwrap()).unwrap();
    let words: Vec<&str> = g["words"].as_array().unwrap().iter().map(|x| x.as_str().unwrap()).collect();
    for (k, instr, strconv, dict) in [("1", "window", "ansi_roundtrip", "text_compare"), ("2", "nls_find", "unicode", "ignore_case")] {
        let e = Engine::new(&CompatSettings { text_engine: "auto".into(), locale: "ja-JP".into(), instr_mode: instr.into(), strconv_mode: strconv.into(), trim_chars: " \u{3000}".into(), dict_mode: dict.into() }).unwrap();
        assert!(e.is_native());
        let mut bad = Vec::new();
        for (i, a) in words.iter().enumerate() {
            let row: String = words.iter().map(|b| match e.compare(a, b) { Ordering::Less => '<', Ordering::Equal => '=', _ => '>' }).collect();
            if row != g[k]["compare"][i].as_str().unwrap() { bad.push(format!("compare {a:?}")); }
            let row: String = words.iter().map(|b| if e.dict_equals(a, b) { '1' } else { '0' }).collect();
            if row != g[k]["dict"][i].as_str().unwrap() { bad.push(format!("dict {a:?}")); }
            for (j, b) in words.iter().enumerate() {
                if json!(e.instr(a, b)) != g[k]["instr"][i][j] { bad.push(format!("instr {a:?} {b:?} {} / {}", e.instr(a, b), g[k]["instr"][i][j])); }
            }
            if e.strconv_narrow(a) != g[k]["narrow"][i] { bad.push(format!("narrow {a:?} {:?} / {}", e.strconv_narrow(a), g[k]["narrow"][i])); }
        }
        assert!(bad.is_empty(), "{k}: {} 件 {:?}", bad.len(), &bad[..bad.len().min(30)]);
    }
}

/// Access の読み方を通しで(cscript → VBScript → ADODB)。ACE は Actions に無いので、
/// Windows に付いている 32 ビットの Jet と .mdb で同じ道を確かめる(ACE と .accdb は実機待ち)。
/// Actions は英語の Windows で、Jet が日本語のファイル名を扱えないため、名前は英数字にする
#[cfg(windows)]
#[test]
fn access_through_cscript() {
    let cscript = r"%SystemRoot%\SysWOW64\cscript.exe";
    let d = tempfile::tempdir().unwrap();
    let mdb = d.path().join("sample (1).mdb");
    let provider = "Microsoft.Jet.OLEDB.4.0";
    let make = d.path().join("make.vbs");
    let vbs = format!("Set c = CreateObject(\"ADOX.Catalog\")\r\nc.Create \"Provider={provider};Data Source=\" & WScript.Arguments(0)\r\nSet n = c.ActiveConnection\r\n\
        n.Execute \"CREATE TABLE [T] ([ID] INT, [Name] TEXT(50), [Memo] MEMO, [At] DATETIME, [Num] DOUBLE)\"\r\n\
        n.Execute \"INSERT INTO [T] VALUES (1, 'a' & Chr(9) & 'b\\c', 'x' & Chr(13) & Chr(10) & 'y', #2021/04/01 13:05:00#, 1.5)\"\r\n\
        n.Execute \"INSERT INTO [T] VALUES (2, NULL, '', #2021/04/02#, NULL)\"\r\n");
    std::fs::write(&make, vbs).unwrap();
    let ok = std::process::Command::new(coil_core::os::expand_env(cscript)).args(["//nologo"]).arg(&make).arg(&mdb).output().unwrap();
    assert!(mdb.is_file() && ok.stderr.is_empty(), "{}", String::from_utf8_lossy(&ok.stderr));
    let s = settings(json!({"data_source": "access", "db_folder": "x\\", "db_file": "x.accdb", "table_name": "T", "target_url": "http://example.invalid/", "filter_nos": "a", "provider": provider,
        "cscript": {"paths": ["%SystemRoot%\\System32\\cscript.exe", cscript], "timeout_sec": 60}}));
    let r = Source::from_settings(&s, &app::Paths::at(d.path().join("local")), &Log::none());
    let t = r.read(&mdb.display().to_string(), "T").unwrap_or_else(|e| panic!("{} {} {}", e.stage, e.number, e.description)); // 64 ビットに無ければ 32 ビットで読み直す
    assert_eq!(t.fields, ["ID", "Name", "Memo", "At", "Num"]);
    assert_eq!(t.rows.len(), 2);
    assert_eq!(t.rows[0][1].as_deref(), Some("a\tb\\c"));
    assert_eq!(t.rows[0][2].as_deref(), Some("x\r\ny"));
    assert_eq!(t.rows[0][4].as_deref(), Some("1.5"));
    assert!(t.rows[0][3].as_deref().unwrap().contains("2021"));
    assert_eq!((t.rows[1][1].as_deref(), t.rows[1][4].as_deref()), (None, None));
    let e = r.read(&mdb.display().to_string(), "無い表").unwrap_err();
    assert_eq!(e.stage, "OPEN");
    let e = r.read(&d.path().join("無い.mdb").display().to_string(), "T").unwrap_err();
    assert_eq!(e.stage, "CONNECT");
    assert!(names(&d.path().join("local/work")).is_empty()); // 一時ファイルを残さない
}
