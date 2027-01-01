//! 連携契約 v1(ランチャー ⇔ 業務ツール)の、ツール側の仕組み(docs/連携契約_v1.md)
//!
//! ```text
//! 動いている exe   runtime\state.json に pid・起動時刻・モード・URL・状態を書く
//!                  runtime\stop_request.json を 0.3 秒ごとに見る → runtime\stop_reply.json に答える
//! 別に起こした exe --status は state.json と pid(起動時刻つき)で答える
//!                  --stop は頼みを置いて答えを待つ
//! ```
//! デスクトップ版はポートを開かないので、停止の頼みは両モードともファイルで受ける。
//! 標準出力には通知だけを書き、書けなくても止まらない(println! は使わない)。
use std::io::Write;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};

use crate::app::{self, Paths};
use crate::instance;
use crate::monitor;
use crate::services::Services;

/// デスクトップ版: 画面から知らせが来なくても、これだけ経てば準備完了とする
const READY_FALLBACK: Duration = Duration::from_secs(20);
/// 停止を頼まれてから、画面の答え・マスタの読込の終わりを待つ長さ
const STOP_WAIT: Duration = Duration::from_secs(8);

pub fn out_line(text: &str) {
    let mut o = std::io::stdout().lock();
    let _ = o.write_all(text.as_bytes()).and_then(|()| o.write_all(b"\n")).and_then(|()| o.flush());
}

static LAUNCHER: AtomicBool = AtomicBool::new(false);
/// --launcher-protocol 1 で起こされたか(ブラウザ・エラーの窓を自分で出さない)
pub fn launcher() -> bool {
    LAUNCHER.load(Ordering::SeqCst)
}
pub fn set_launcher(on: bool) {
    LAUNCHER.store(on, Ordering::SeqCst);
}
/// 契約の確認のときだけ、起動直後から処理中として振る舞う
pub fn test_busy() -> bool {
    launcher() && std::env::var("LAUNCHER_CONTRACT_TEST_BUSY").is_ok_and(|v| v.trim() == "1")
}

pub fn emit(event: &str, mode: &str, pid: u32, extra: Value) {
    if !launcher() {
        return;
    }
    let mut m = json!({"protocol": 1, "event": event, "app_id": app::APP_ID, "mode": mode, "pid": pid, "version": app::VERSION});
    if let Value::Object(x) = extra {
        m.as_object_mut().unwrap().extend(x);
    }
    out_line(&m.to_string());
}
pub fn emit_error(mode: &str, code: &str, message: &str) {
    emit("error", mode, std::process::id(), json!({"code": code, "message": message}));
}

fn runtime(name: &str) -> PathBuf {
    Paths::current().runtime.join(name)
}
fn write_json(name: &str, v: &Value) {
    let p = runtime(name);
    let tmp = p.with_extension("json.tmp");
    let _ = std::fs::write(&tmp, v.to_string()).and_then(|()| std::fs::rename(&tmp, &p));
}
fn read_json(name: &str) -> Option<Value> {
    serde_json::from_slice(&std::fs::read(runtime(name)).ok()?).ok()
}
fn remove(name: &str) {
    let _ = std::fs::remove_file(runtime(name));
}
const STATE: &str = "state.json";
const REQUEST: &str = "stop_request.json";
const REPLY: &str = "stop_reply.json";

// ---------------------------------------------------------------------- プロセス(pid は起動時刻と組で確かめる)
#[cfg(windows)]
pub mod process {
    use std::ffi::c_void;
    #[link(name = "kernel32")]
    extern "system" {
        fn OpenProcess(access: u32, inherit: i32, pid: u32) -> *mut c_void;
        fn GetProcessTimes(h: *mut c_void, c: *mut u64, e: *mut u64, k: *mut u64, u: *mut u64) -> i32;
        fn GetExitCodeProcess(h: *mut c_void, code: *mut u32) -> i32;
        fn TerminateProcess(h: *mut c_void, code: u32) -> i32;
        fn CloseHandle(h: *mut c_void) -> i32;
    }
    /// 起動時刻(OS の値)。動いていなければ None
    pub fn started(pid: u32) -> Option<u64> {
        unsafe {
            let h = OpenProcess(0x1000, 0, pid);
            if h.is_null() {
                return None;
            }
            let (mut c, mut e, mut k, mut u, mut code) = (0, 0, 0, 0, 0);
            let ok = GetProcessTimes(h, &mut c, &mut e, &mut k, &mut u) != 0 && GetExitCodeProcess(h, &mut code) != 0 && code == 259;
            CloseHandle(h);
            ok.then_some(c)
        }
    }
    /// 起動時刻を 1970 年からの秒にしたもの(前の版の記録と比べる)
    pub fn started_unix(pid: u32) -> Option<f64> {
        started(pid).map(|t| t as f64 / 1e7 - 11_644_473_600.0)
    }
    pub fn kill(pid: u32) -> bool {
        unsafe {
            let h = OpenProcess(1, 0, pid);
            if h.is_null() {
                return false;
            }
            let ok = TerminateProcess(h, 1) != 0;
            CloseHandle(h);
            ok
        }
    }
}
#[cfg(not(windows))]
pub mod process {
    pub fn started(pid: u32) -> Option<u64> {
        let stat = std::fs::read_to_string(format!("/proc/{pid}/stat")).ok()?;
        let f: Vec<&str> = stat.rsplit_once(')')?.1.split_whitespace().collect();
        if f.first() == Some(&"Z") { None } else { f.get(19)?.parse().ok() }
    }
    pub fn started_unix(pid: u32) -> Option<f64> {
        let boot = std::fs::read_to_string("/proc/stat").ok()?.lines().find_map(|l| l.strip_prefix("btime ")?.trim().parse::<f64>().ok())?;
        Some(boot + started(pid)? as f64 / 100.0)
    }
    pub fn kill(pid: u32) -> bool {
        std::process::Command::new("kill").args(["-9", &pid.to_string()]).status().is_ok_and(|s| s.success())
    }
}

// ---------------------------------------------------------------------- 動いている側
struct Live {
    svc: Arc<Services>,
    url: String,
    nonce: String,
    started: u64,
    ready: bool,
    began: Instant,
    stopping: bool,
    written: String,
}
static LIVE: OnceLock<Mutex<Live>> = OnceLock::new();
fn live() -> Option<std::sync::MutexGuard<'static, Live>> {
    LIVE.get().map(|m| m.lock().unwrap_or_else(|e| e.into_inner()))
}

/// 起動を始めた(錠を握ったあと)
pub fn begin(svc: Arc<Services>) {
    remove(REQUEST);
    remove(REPLY);
    let l = Live {
        svc, url: String::new(), nonce: app::hex_id(), started: process::started(std::process::id()).unwrap_or(0), ready: false,
        began: Instant::now(), stopping: false, written: String::new(),
    };
    if LIVE.set(Mutex::new(l)).is_ok() {
        write_state();
        std::thread::spawn(|| {
            let mut asked = None;
            loop {
                std::thread::sleep(Duration::from_millis(300));
                if live().is_some_and(|l| l.stopping) {
                    continue;
                }
                if live().is_some_and(|l| !l.ready && l.svc.mode == instance::DESKTOP && l.began.elapsed() > READY_FALLBACK) {
                    ready("");
                }
                handle_request(&mut asked);
                write_state();
            }
        });
    }
}

/// 業務の画面を開ける状態になった(1 回だけ知らせる)
pub fn ready(url: &str) {
    let Some(mode) = live().and_then(|mut l| {
        l.url = url.into();
        (!std::mem::replace(&mut l.ready, true)).then_some(l.svc.mode)
    }) else { return };
    write_state();
    let mut extra = json!({"reused": false});
    if mode == instance::BROWSER {
        extra = json!({"url": url, "reused": false});
    }
    emit("ready", mode, std::process::id(), extra);
}
/// 画面が開いた(デスクトップ版はここで準備完了)
pub fn page_opened() {
    if live().is_some_and(|l| l.svc.mode == instance::DESKTOP) {
        ready("");
    }
}

/// --stop の判断。Err(None) = 画面の答え・読込の終わりを少し待つ
fn decide(svc: &Services, ready: bool, waited: bool) -> Result<(), Option<String>> {
    let reading = |j: &Value| j["name"] == monitor::READING;
    // 見るだけの読込のほかに、止めてはいけない理由があるか
    if let Some(why) = refuse_but(svc, reading) {
        return Err(Some(why));
    }
    let waiting = svc.monitor.visits().waiting();
    if !waited && (!ready || waiting || svc.jobs.count() > 0) {
        return Err(None);
    }
    if waiting && svc.left_unsaved() {
        return Err(Some("画面がまだ答えないため、保存していない変更があるか分かりません。少し待ってからもう一度止めてください。".into()));
    }
    Ok(())
}

/// 止めてはいけない理由。無ければ None
fn refuse(svc: &Services) -> Option<String> {
    refuse_but(svc, |_| false)
}
fn refuse_but(svc: &Services, skip: impl Fn(&Value) -> bool) -> Option<String> {
    if test_busy() {
        return Some("処理中です（契約確認の試験）。終わってから止めてください。".into());
    }
    if let Some(j) = svc.jobs.snapshot().iter().find(|j| !skip(j)) {
        return Some(format!("処理中です（{}）。終わってから止めてください。", j["name"].as_str().unwrap_or("")));
    }
    svc.unsaved().then(|| "マスタ整備に、保存していない変更があります。画面で保存するか、元に戻してから止めてください。".into())
}

/// 窓の × を押したときに確かめる理由
pub fn busy_reason() -> Option<String> {
    let svc = live().map(|l| l.svc.clone())?;
    refuse(&svc)
}

fn write_state() {
    let Some((svc, ready)) = live().map(|l| (l.svc.clone(), l.ready)) else { return };
    let state = if !ready { "starting" } else if refuse(&svc).is_some() { "busy" } else { "ready" };
    let Some(mut l) = live() else { return };
    if l.stopping {
        return;
    }
    let v = json!({
        "app_id": app::APP_ID, "pid": std::process::id(), "started": l.started, "mode": svc.mode, "url": l.url, "state": state,
        "nonce": l.nonce, "version": app::VERSION,
    });
    if v.to_string() != l.written {
        write_json(STATE, &v);
        l.written = v.to_string();
    }
}

/// 終わるときに、自分が書いた状態だけを片付ける
pub fn finish() {
    if let Some(mut l) = live() {
        l.stopping = true;
    }
    if read_json(STATE).is_some_and(|v| v["pid"] == json!(std::process::id())) {
        remove(STATE);
    }
}

/// asked は、答えを待っている頼みと、受けた時刻。新しい頼みが来たらそちらを優先する
fn handle_request(asked: &mut Option<(Value, Instant)>) {
    if let Some(req) = read_json(REQUEST) {
        remove(REQUEST);
        *asked = Some((req, Instant::now()));
    }
    let Some((req, at)) = asked.take() else { return };
    let Some((svc, nonce, ready)) = live().map(|l| (l.svc.clone(), l.nonce.clone(), l.ready)) else { return };
    let answer = |code: i32, m: &str| write_json(REPLY, &json!({"id": req["id"], "code": code, "message": m}));
    if req["nonce"] != json!(nonce) {
        return answer(1, "停止の頼みが、いま動いているもの宛てではありません。");
    }
    let force = req["force"] == json!(true);
    if !force {
        match decide(&svc, ready, at.elapsed() >= STOP_WAIT) {
            Ok(()) => {}
            Err(None) => return *asked = Some((req, at)),
            Err(Some(why)) => {
                svc.serverlog.info(format!("停止の頼みを断りました: {why}"));
                return answer(3, &why);
            }
        }
    }
    finish();
    answer(0, "終了します。");
    if force {
        // 処理が終わらなくても 5 秒で終わる
        std::thread::spawn(|| {
            std::thread::sleep(Duration::from_secs(5));
            std::process::exit(0);
        });
    }
    svc.request_stop(if force { "--stop --force" } else { "--stop" });
}

// ---------------------------------------------------------------------- 別に起こした側(--status / --stop / 2 つ目の起動)
pub struct Seen {
    /// stopped / starting / ready / busy
    pub state: String,
    pub mode: Option<String>,
    pub pid: Option<u32>,
    pub url: String,
    nonce: String,
    started: Option<u64>,
}

pub fn seen() -> Seen {
    let file = read_json(STATE);
    if let Some(v) = &file {
        let pid = v["pid"].as_u64().unwrap_or(0) as u32;
        let started = v["started"].as_u64();
        if started.is_some() && process::started(pid) == started {
            let s = |k: &str| v[k].as_str().unwrap_or("").to_string();
            return Seen { state: s("state"), mode: Some(s("mode")), pid: Some(pid), url: s("url"), nonce: s("nonce"), started };
        }
    }
    let none = Seen { state: "stopped".into(), mode: None, pid: None, url: String::new(), nonce: String::new(), started: None };
    if instance::running() {
        if let Some((pid, url)) = legacy().filter(|_| instance::running_kind().is_none()) {
            return Seen { state: "ready".into(), mode: Some(instance::BROWSER.into()), pid: Some(pid), url, ..none };
        }
        return Seen { state: "starting".into(), mode: instance::running_kind().map(str::to_string), ..none };
    }
    if file.is_some() {
        remove(STATE); // 前に落ちたときの残り
    }
    none
}

pub fn wait_ready(limit: Duration) -> Seen {
    let end = Instant::now() + limit;
    loop {
        let s = seen();
        if s.state != "starting" || Instant::now() > end {
            return s;
        }
        std::thread::sleep(Duration::from_millis(200));
    }
}

fn label(mode: Option<&str>) -> &'static str {
    match mode {
        Some("browser") => "ブラウザ版",
        Some("desktop") => "デスクトップ版",
        _ => "",
    }
}

/// (標準出力の 1 行, 終了コード)
pub fn status(text: bool) -> (String, i32) {
    let s = seen();
    let name = label(s.mode.as_deref());
    let at = if s.url.is_empty() { String::new() } else { format!("({})", s.url) };
    let (message, code) = match s.state.as_str() {
        "ready" => (format!("{name}が使えます{at}"), 0),
        "busy" => (format!("{name}が使えます(処理中か、保存していない変更があります){at}"), 0),
        "starting" => (format!("{}準備中です", if name.is_empty() { String::new() } else { format!("{name}の") }), 2),
        _ => ("動いていません".into(), 1),
    };
    if text {
        return (message, code);
    }
    let mut m = Map::from_iter([
        ("protocol".to_string(), json!(1)), ("app_id".into(), json!(app::APP_ID)), ("state".into(), json!(s.state)), ("mode".into(), json!(s.mode)), ("pid".into(), json!(s.pid)),
    ]);
    if !s.url.is_empty() {
        m.insert("url".into(), json!(s.url));
    }
    m.insert("message".into(), json!(message));
    (Value::Object(m).to_string(), code)
}

fn wait_gone(pid: u32, started: Option<u64>, limit: Duration) -> bool {
    let end = Instant::now() + limit;
    while Instant::now() < end {
        let now = process::started(pid);
        if now.is_none() || (started.is_some() && now != started) {
            return true;
        }
        std::thread::sleep(Duration::from_millis(200));
    }
    false
}

/// (標準出力の 1 行, 0 = 止めた・動いていない / 3 = 処理中・未保存 / 1 = 失敗)
pub fn stop(force: bool) -> (String, i32) {
    // 起動の途中でも、相手が分かれば頼む(待つかどうかは動いている側が決める)
    let end = Instant::now() + Duration::from_secs(if force { 3 } else { 10 });
    let mut s = seen();
    while s.state == "starting" && s.pid.is_none() && Instant::now() < end {
        std::thread::sleep(Duration::from_millis(200));
        s = seen();
    }
    if s.state == "stopped" {
        return ("動いていません(止める必要はありません)。".into(), 0);
    }
    let Some(pid) = s.pid else {
        return ("起動の途中で、止める相手を確かめられませんでした。少し待ってからもう一度止めてください。".into(), 1);
    };
    if s.nonce.is_empty() {
        return stop_legacy(pid, force);
    }
    let name = label(s.mode.as_deref());
    let id = app::hex_id();
    remove(REPLY);
    write_json(REQUEST, &json!({"id": id, "force": force, "nonce": s.nonce}));
    let end = Instant::now() + Duration::from_secs(if force { 5 } else { 12 });
    let mut reply = None;
    while reply.is_none() && Instant::now() < end && process::started(pid) == s.started {
        std::thread::sleep(Duration::from_millis(100));
        reply = read_json(REPLY).filter(|r| r["id"] == json!(id));
    }
    remove(REQUEST);
    if let Some(r) = &reply {
        remove(REPLY);
        let code = r["code"].as_i64().unwrap_or(1) as i32;
        if code != 0 {
            return (r["message"].as_str().unwrap_or("止められませんでした。").into(), code);
        }
    }
    if (reply.is_some() || process::started(pid) != s.started) && wait_gone(pid, s.started, Duration::from_secs(20)) {
        return (format!("{name}を終了しました。"), 0);
    }
    if force && process::kill(pid) && wait_gone(pid, s.started, Duration::from_secs(10)) {
        return (format!("{name}が答えないので強制終了しました。"), 0);
    }
    if reply.is_some() {
        return (format!("{name}は終了の手続きをしましたが、まだ動いています。"), 1);
    }
    (format!("{name}が答えません(固まっているかもしれません)。強制終了するときは --stop --force で止めてください。"), 1)
}

// ---------------------------------------------------------------------- 前の版(Python)が動いているとき。入れ替えの直後だけ使う
/// 前の版の記録(runtime\instance.json)。番号と起動時刻の両方が合うときだけ (pid, URL)
fn legacy() -> Option<(u32, String)> {
    let v = read_json("instance.json")?;
    let pid = v["pid"].as_u64()? as u32;
    let near = (process::started_unix(pid)? - v["pid_start"].as_f64()?).abs() <= 2.0;
    near.then(|| (pid, v["url"].as_str().unwrap_or("").to_string()))
}

fn stop_legacy(pid: u32, force: bool) -> (String, i32) {
    let token = read_json("instance.json").map(|v| v["token"].clone()).unwrap_or(Value::Null);
    let url = legacy().map(|(_, u)| u).unwrap_or_default();
    let answer = post(&url, "/api/shutdown", &json!({"token": token, "reason": "--stop", "force": force}));
    if answer.as_ref().is_some_and(|(code, _)| *code == 409) {
        return ("前の版が処理中です。終わってから止めてください。".into(), 3);
    }
    if answer.is_some_and(|(c, _)| c == 200) && wait_gone(pid, None, Duration::from_secs(20)) {
        return ("前の版を終了しました。".into(), 0);
    }
    if force && process::kill(pid) && wait_gone(pid, None, Duration::from_secs(10)) {
        return ("前の版が答えないので強制終了しました。".into(), 0);
    }
    ("前の版が答えません。強制終了するときは --stop --force で止めてください。".into(), 1)
}

/// 127.0.0.1 だけへの小さな POST
fn post(url: &str, path: &str, body: &Value) -> Option<(u16, String)> {
    use std::io::Read;
    let addr = url.strip_prefix("http://")?.trim_end_matches('/');
    let mut s = std::net::TcpStream::connect_timeout(&addr.parse().ok().filter(|a: &std::net::SocketAddr| a.ip().is_loopback())?, Duration::from_secs(2)).ok()?;
    s.set_read_timeout(Some(Duration::from_secs(5))).ok()?;
    let b = body.to_string();
    write!(s, "POST {path} HTTP/1.0\r\nHost: {addr}\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{b}", b.len()).ok()?;
    let mut text = String::new();
    s.read_to_string(&mut text).ok()?;
    Some((text.split_whitespace().nth(1)?.parse().ok()?, text))
}
