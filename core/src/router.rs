//! 画面と API の振り分け。ブラウザ版(Axum)とデスクトップ版(窓)のどちらも、ここを通る。
use std::sync::{Arc, Mutex};
use std::time::Duration;

use base64::Engine as _;
use rust_embed::RustEmbed;
use serde_json::{json, Map, Value};
use sha1::{Digest, Sha1};

use crate::form::Form;
use crate::logout::{self, LogFile};
use crate::maintenance::{LoadError, Session};
use crate::os;
use crate::pyjson;
use crate::services::Services;
use crate::settings_file::{self, SaveError};
use crate::table::{with_timeout, PROBE};
use crate::{app, control};

#[derive(RustEmbed)]
#[folder = "../web"]
struct Web;

#[derive(Clone, Copy, PartialEq)]
pub enum Transport {
    /// ブラウザ版(待ち受けの番号)
    Http(u16),
    /// デスクトップ版の窓(ポートを使わない)
    Bridge,
}

pub struct Request<'a> {
    pub method: &'a str,
    /// ? から後ろも含む
    pub target: &'a str,
    pub headers: &'a [(String, String)],
    pub body: &'a [u8],
    pub transport: Transport,
}
impl Request<'_> {
    fn header(&self, name: &str) -> Option<&str> {
        self.headers.iter().find(|(k, _)| k.eq_ignore_ascii_case(name)).map(|(_, v)| v.as_str())
    }
    /// この画面から来たか(ブラウザ版は Origin、窓は常に自分)
    fn own_origin(&self) -> bool {
        match self.transport {
            Transport::Bridge => true,
            Transport::Http(p) => self.header("Origin").is_some_and(|o| o == format!("http://127.0.0.1:{p}") || o == format!("http://localhost:{p}")),
        }
    }
    fn query(&self, key: &str) -> Option<String> {
        let (_, q) = self.target.split_once('?')?;
        q.split('&').filter_map(|kv| kv.split_once('=')).map(|(k, v)| (unquote(k), unquote(v))).find(|(k, v)| k == key && !v.is_empty()).map(|(_, v)| v)
    }
    fn query_int(&self, key: &str) -> Option<i64> {
        self.query(key)?.trim().parse().ok()
    }
    fn json(&self) -> Result<Map<String, Value>, Fail> {
        if self.body.is_empty() {
            return Ok(Map::new());
        }
        match serde_json::from_slice(self.body) {
            Ok(Value::Object(m)) => Ok(m),
            Ok(_) => Err(Fail::new(400, "JSONオブジェクトを送信してください", "bad_json")),
            Err(_) => Err(Fail::new(400, "JSONの形式が正しくありません", "bad_json")),
        }
    }
}

fn unquote(s: &str) -> String {
    percent_encoding::percent_decode_str(&s.replace('+', " ")).decode_utf8_lossy().into_owned()
}

#[derive(Debug)]
pub struct Reply {
    pub status: u16,
    pub headers: Vec<(&'static str, String)>,
    pub body: Vec<u8>,
}

/// 断る返事
struct Fail {
    status: u16,
    message: String,
    code: &'static str,
    extra: Value,
}
impl Fail {
    fn new(status: u16, message: impl Into<String>, code: &'static str) -> Fail {
        Fail { status, message: message.into(), code, extra: Value::Null }
    }
}
type Answer = Result<Reply, Fail>;

fn reply(status: u16, ctype: &str, cache: &str, body: Vec<u8>) -> Reply {
    Reply { status, headers: vec![("Content-Type", ctype.into()), ("Cache-Control", cache.into())], body }
}
fn send(v: Value) -> Answer {
    Ok(json_reply(200, &v))
}
fn json_reply(status: u16, v: &Value) -> Reply {
    reply(status, "application/json; charset=utf-8", "no-store", pyjson::dumps(v).into_bytes())
}
fn ok_with(mut v: Value) -> Answer {
    v["ok"] = json!(true);
    send(v)
}

/// 前の版の str(値) と同じ文字
fn text_of(v: Option<&Value>) -> String {
    match v {
        None => String::new(),
        Some(Value::String(s)) => s.clone(),
        Some(Value::Null) => "None".into(),
        Some(Value::Bool(b)) => if *b { "True".into() } else { "False".into() },
        Some(x) => pyjson::dumps(x),
    }
}
fn truthy(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Number(n)) => n.as_f64() != Some(0.0),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
    }
}
fn cut(s: String, n: usize) -> String {
    s.chars().take(n).collect()
}
fn lock<T>(m: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

pub fn handle(svc: &Services, req: &Request) -> Reply {
    let path = req.target.split('?').next().unwrap_or("/");
    let path = percent_encoding::percent_decode_str(path).decode_utf8_lossy().into_owned();
    let path = if path.is_empty() { "/".to_string() } else { path };
    let done = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| dispatch(svc, req, &path)));
    let mut r = match done {
        Ok(Ok(r)) => r,
        Ok(Err(f)) if f.code == "internal" => internal(svc, req.method, &path, &f.message),
        Ok(Err(f)) => {
            let mut v = json!({"ok": false, "error": f.message, "code": f.code});
            if let Value::Object(x) = f.extra {
                v.as_object_mut().unwrap().extend(x);
            }
            json_reply(f.status, &v)
        }
        Err(p) => {
            let why = p.downcast_ref::<String>().cloned().or_else(|| p.downcast_ref::<&str>().map(|s| s.to_string())).unwrap_or_default();
            internal(svc, req.method, &path, &why)
        }
    };
    if path == "/api/health" && (req.method == "GET" || req.method == "OPTIONS") {
        r.headers.push(("Access-Control-Allow-Origin", "*".into()));
    }
    r.headers.push(("X-Content-Type-Options", "nosniff".into()));
    r.headers.push(("Referrer-Policy", "no-referrer".into()));
    r
}

fn internal(svc: &Services, method: &str, path: &str, why: &str) -> Reply {
    svc.serverlog.error(format!("要求処理で例外 {method} {path}\n{why}"));
    svc.record("エラー", false, why, json!({"method": method, "path": path}));
    json_reply(500, &json!({"ok": false, "error": "サーバー内部エラーが発生しました。ログ（サーバーのログ）を確認してください。", "code": "internal"}))
}

fn dispatch(svc: &Services, req: &Request, path: &str) -> Answer {
    if let Transport::Http(port) = req.transport {
        let host = req.header("Host").unwrap_or("").to_lowercase();
        if !host.is_empty() && host != format!("127.0.0.1:{port}") && host != format!("localhost:{port}") {
            return Err(Fail::new(403, "許可されていないホスト名です", "bad_host"));
        }
        if req.method == "POST" && req.header("Origin").is_some_and(|o| !o.is_empty()) && !req.own_origin() {
            return Err(Fail::new(403, "許可されていない送信元です", "bad_origin"));
        }
    }
    if req.method == "OPTIONS" {
        return Ok(Reply { status: 204, headers: vec![("Content-Type", "application/json; charset=utf-8".into()), ("Allow", "GET, POST, OPTIONS".into())], body: Vec::new() });
    }
    let get = req.method == "GET" || req.method == "HEAD";
    let post = req.method == "POST";
    let parts: Vec<&str> = path.split('/').skip(1).collect();
    // (GET で受けるか, 処理)。同じ道を違う方法で呼ばれたら 405
    let mut known = false;
    macro_rules! on {
        (GET, $cond:expr, $run:expr) => {
            if $cond {
                known = true;
                if get {
                    return $run;
                }
            }
        };
        (POST, $cond:expr, $run:expr) => {
            if $cond {
                known = true;
                if post {
                    return $run;
                }
            }
        };
    }
    on!(GET, path == "/", page(svc, "coilmaster.html"));
    on!(GET, path == "/maintenance", page(svc, "maintenance.html"));
    on!(GET, path == "/system", page(svc, "system.html"));
    on!(GET, path == "/api/health", send(svc.health(req.header("Origin").is_none_or(str::is_empty) || req.own_origin())));
    on!(GET, path == "/api/status", status(svc));
    on!(GET, path == "/api/system/logs", logs_list(svc, req));
    on!(GET, path == "/api/system/logs/view", logs_view(svc, req));
    on!(GET, path == "/api/system/logs/search", logs_search(svc, req));
    on!(POST, path == "/api/client/register", client(svc, req, "register"));
    on!(POST, path == "/api/client/heartbeat", client(svc, req, "heartbeat"));
    on!(POST, path == "/api/client/signal", client(svc, req, "signal"));
    on!(POST, path == "/api/shutdown", shutdown(svc, req));
    on!(POST, path == "/api/coilmaster/open", form_open(svc, req));
    if let ["api", "coilmaster", id, what] = parts[..] {
        on!(GET, !id.is_empty() && matches!(what, "state" | "freshness"), form_get(svc, id, what));
        on!(POST, !id.is_empty() && matches!(what, "filter" | "select" | "url-click" | "close"), form_post(svc, req, id, what));
    }
    on!(POST, path == "/api/system/clipboard", clipboard(svc, req));
    on!(POST, path == "/api/system/open-target-url", open_target(svc));
    on!(POST, path == "/api/maintenance/load", sheet_load(svc, req));
    on!(POST, path == "/api/maintenance/open-folder", open_folder(svc));
    on!(GET, path == "/api/maintenance/db-path", ok_with(path_info(svc)));
    on!(POST, path == "/api/maintenance/db-path/test", db_path_test(svc, req));
    on!(POST, path == "/api/maintenance/db-path", db_path_save(svc, req));
    on!(GET, path == "/api/maintenance/filter-nos", nos_get(svc));
    on!(POST, path == "/api/maintenance/filter-nos/check", nos_check(svc, req));
    on!(POST, path == "/api/maintenance/filter-nos", nos_save(svc, req));
    on!(GET, path == "/api/maintenance/settings", maint_settings(svc));
    if let ["api", "maintenance", id, what] = parts[..] {
        on!(POST, !id.is_empty() && matches!(what, "run" | "reset" | "save"), sheet_post(svc, req, id, what));
        on!(GET, !id.is_empty() && matches!(what, "info" | "preview"), sheet_get(svc, req, id, what));
    }
    if known {
        return Err(Fail::new(405, "許可されていないメソッドです", "method_not_allowed"));
    }
    if get {
        if let Some(f) = path.strip_prefix("/static/").and_then(|p| Web::get(&format!("static/{p}"))) {
            return Ok(reply(200, content_type(path), "no-cache", f.data.into_owned()));
        }
    }
    Err(Fail::new(404, "見つかりません", "not_found"))
}

fn content_type(path: &str) -> &'static str {
    match path.rsplit('.').next().unwrap_or("") {
        "css" => "text/css; charset=utf-8",
        "js" => "text/javascript; charset=utf-8",
        "html" => "text/html; charset=utf-8",
        "svg" => "image/svg+xml",
        "png" => "image/png",
        "ico" => "image/x-icon",
        _ => "application/octet-stream",
    }
}

fn page(svc: &Services, name: &str) -> Answer {
    let boot = json!({"app_name": svc.cfg.app_name, "version": app::VERSION, "monitor": svc.cfg.monitor.to_client()});
    let esc = |s: &str| s.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;").replace('"', "&quot;").replace('\'', "&#x27;");
    svc.monitor.visits().serve();
    let raw = Web::get(name).map(|f| String::from_utf8_lossy(&f.data).into_owned()).unwrap_or_default();
    let html = raw.replace("{{app_name}}", &esc(&svc.cfg.app_name)).replace("{{version}}", app::VERSION).replace("{{boot_json}}", &esc(&pyjson::dumps_ascii(&boot)));
    Ok(reply(200, "text/html; charset=utf-8", "no-cache", html.into_bytes()))
}

// ---------------------------------------------------------------------- 状態・接続・停止
fn status(svc: &Services) -> Answer {
    let mut v = svc.health(true);
    v["monitor_status"] = svc.monitor.status();
    let p = &svc.paths;
    v["paths"] = json!({"base": p.base.display().to_string(), "runtime": p.runtime.display().to_string(), "logs": p.logs.display().to_string(), "work": p.work.display().to_string()});
    send(v)
}

fn client(svc: &Services, req: &Request, what: &str) -> Answer {
    let d = req.json()?;
    let id = if truthy(d.get("client_id")) { text_of(d.get("client_id")).trim().to_string() } else { String::new() };
    if id.is_empty() || id.chars().count() > 64 {
        return Err(Fail::new(400, "client_id が必要です", "bad_client"));
    }
    let page = cut(text_of(d.get("page")), 200);
    let hidden = text_of(d.get("visibility")).to_lowercase() == "hidden";
    let sheet = d.get("sheet").and_then(Value::as_str).unwrap_or("");
    let dirty = d.get("dirty") == Some(&json!(true));
    let seq = d.get("seq").and_then(Value::as_i64);
    let event = if what == "signal" { text_of(d.get("event")).trim().to_lowercase() } else { String::new() };
    let mut visits = svc.monitor.visits(); // この合図を扱い終えるまで握る
    // 戻れる形で離れた画面に書きかけがあるときだけは、閉じたとせず裏の画面として残す
    let kept = event == "closed" && dirty && d.get("detail").is_some_and(|x| x["persisted"] == json!(true));
    let taken = if event == "closed" && !kept {
        visits.close(&id, seq, sheet)
    } else {
        // 番号の無い合図は、表に出ているかどうかで見分ける
        let away = !kept && match d.get("leaving") {
            Some(v) => *v == json!(true),
            None => hidden || crate::monitor::BACKGROUND.contains(&event.as_str()),
        };
        let ok = visits.accept(&id, seq, away);
        if ok {
            visits.arrive(sheet);
        }
        ok
    };
    if !taken {
        return send(json!({"ok": true, "client_state": "ignored", "instance_id": svc.instance_id}));
    }
    let mut r = match what {
        "register" => svc.monitor.register(&id, &page, hidden),
        "heartbeat" => svc.monitor.heartbeat(&id, &page, hidden, &cut(text_of(d.get("reason")), 40)),
        _ => {
            let vis = if !d.contains_key("visibility") { "" } else if hidden { "hidden" } else { "visible" };
            let none = Map::new();
            svc.monitor.signal(&id, if kept { "pagehide-persisted" } else { &event }, vis, &page, d.get("detail").and_then(Value::as_object).unwrap_or(&none))
        }
    };
    svc.monitor.report_dirty(&id, dirty, sheet);
    drop(visits);
    r["instance_id"] = json!(svc.instance_id);
    if what == "register" {
        r["monitor"] = svc.cfg.monitor.to_client();
        r["app_name"] = json!(svc.cfg.app_name);
        r["version"] = json!(app::VERSION);
        control::page_opened(); // デスクトップ版は、画面が出たところで準備完了を知らせる
    }
    send(r)
}

fn shutdown(svc: &Services, req: &Request) -> Answer {
    let d = req.json()?;
    if !(req.own_origin() && d.get("confirm") == Some(&json!(true))) {
        return Err(Fail::new(403, "停止要求を受け付けられません", "forbidden"));
    }
    let mut jobs = svc.jobs.snapshot();
    if control::test_busy() {
        jobs.push(json!({"id": 0, "name": "契約確認の試験", "elapsed_sec": 0.0}));
    }
    if !jobs.is_empty() && !truthy(d.get("force")) {
        return Err(Fail { extra: json!({"jobs": jobs}), ..Fail::new(409, "処理を実行中のため停止できません", "jobs_running") });
    }
    let why = if truthy(d.get("reason")) { cut(text_of(d.get("reason")), 100) } else { "画面からの停止".into() };
    svc.request_stop(&why);
    send(json!({"ok": true, "message": "停止します"}))
}

// ---------------------------------------------------------------------- ログ(状態の画面)
fn file_id(f: &LogFile) -> String {
    Sha1::digest(f.path.display().to_string().as_bytes()).iter().take(8).map(|b| format!("{b:02x}")).collect()
}
fn log_files(svc: &Services, all_pc: bool) -> Vec<LogFile> {
    svc.out.dest.list().into_iter().filter(|f| all_pc || f.own_pc).collect()
}
fn flag(req: &Request, key: &str) -> bool {
    matches!(req.query(key).as_deref(), Some("1" | "true"))
}
fn log_lines(f: &LogFile) -> std::io::Result<Vec<String>> {
    logout::read_text(&f.path, 1_000_000).map(|t| logout::split_lines(&t).into_iter().map(str::to_string).collect())
}

fn logs_list(svc: &Services, req: &Request) -> Answer {
    svc.out.flush(Duration::from_secs(1));
    let files: Vec<Value> = log_files(svc, flag(req, "all_pc")).iter().map(|f| {
        let at = std::time::UNIX_EPOCH + Duration::from_secs_f64(f.mtime);
        json!({
            "where": f.place, "name": f.name, "kind": f.kind, "pc": f.pc, "date": f.date, "size": f.size, "mtime": f.mtime, "own_pc": f.own_pc,
            "id": file_id(f), "updated": chrono::DateTime::<chrono::Local>::from(at).format(app::DATETIME).to_string(),
        })
    }).collect();
    send(json!({"ok": true, "status": svc.out.status(), "files": files}))
}

fn logs_view(svc: &Services, req: &Request) -> Answer {
    let id = req.query("id").unwrap_or_default();
    let q = req.query("q").unwrap_or_default().trim().to_lowercase();
    let limit = match req.query("lines") {
        None => 500,
        Some(_) => req.query_int("lines").map_or(500, |n| n.clamp(10, 5000)),
    } as usize;
    svc.out.flush(Duration::from_secs(1));
    let Some(f) = log_files(svc, true).into_iter().find(|f| file_id(f) == id) else {
        return Err(Fail::new(404, "ログが見つかりません（一覧を更新してください）", "log_not_found"));
    };
    let mut lines = log_lines(&f).map_err(|e| Fail::new(502, format!("ログを読めません: {e}"), "log_read_failed"))?;
    if !q.is_empty() {
        lines.retain(|l| l.to_lowercase().contains(&q));
    }
    let total = lines.len();
    send(json!({"ok": true, "name": f.name, "where": f.place, "total": total, "truncated": total > limit, "lines": lines[total.saturating_sub(limit)..]}))
}

fn logs_search(svc: &Services, req: &Request) -> Answer {
    let q = req.query("q").unwrap_or_default().trim().to_string();
    if q.is_empty() || q.chars().count() > 200 {
        return Err(Fail::new(400, "探す文字を入力してください", "bad_query"));
    }
    let days = req.query_int("days").unwrap_or(7).clamp(1, 400);
    svc.out.flush(Duration::from_secs(1));
    let since = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap_or_default().as_secs_f64() - days as f64 * 86400.0;
    let low = q.to_lowercase();
    let mut hits = Vec::new();
    'files: for f in log_files(svc, flag(req, "all_pc")).iter().filter(|f| f.mtime >= since) {
        for line in log_lines(f).unwrap_or_default().iter().rev().filter(|l| l.to_lowercase().contains(&low)) {
            hits.push(json!({"file": f.name, "id": file_id(f), "where": f.place, "line": line}));
            if hits.len() >= 300 {
                break 'files;
            }
        }
    }
    send(json!({"ok": true, "q": q, "hits": hits, "truncated": hits.len() >= 300}))
}

// ---------------------------------------------------------------------- 包装仕様表示
fn form_of(svc: &Services, id: &str) -> Result<Arc<Mutex<Form>>, Fail> {
    svc.forms.get(id).ok_or_else(|| Fail::new(404, "画面の状態が見つかりません（サーバーの再起動などで破棄されました）", "form_not_found"))
}

fn form_open(svc: &Services, req: &Request) -> Answer {
    let refresh = truthy(req.json()?.get("refresh"));
    svc.refresh_settings();
    let (settings, reader) = (svc.settings(), svc.reader());
    let form = {
        let _job = svc.jobs.track(crate::monitor::READING);
        Form::open(&settings, &reader, svc.engine.clone(), svc.applog.clone(), refresh)
    };
    // DB を実際に読んだとき・読めなかったときだけ記録する
    let failed = form.messages.iter().find(|m| m.kind == "critical");
    if failed.is_some() || !reader.last_hit.load(std::sync::atomic::Ordering::SeqCst) {
        let t = form.table.as_deref();
        let list = |v: Vec<Value>| if v.is_empty() { Value::Null } else { json!(v) };
        svc.record("マスタ読込", failed.is_none(), failed.map_or("", |m| m.text.lines().next().unwrap_or("")), json!({
            "source": settings.source_label(), "path": settings.db_path(), "table": settings.table_name, "refresh": refresh,
            "rows": t.map(|t| t.rows.len()), "fields": t.map(|t| t.fields.len()), "read_ms": t.map(|t| t.read_ms),
            "warnings": list(form.warnings.iter().map(|w| json!(w)).collect()), "messages": list(form.messages.iter().map(|m| json!(m.title)).collect()),
        }));
    }
    let v = form.state(true);
    svc.forms.add(form);
    send(v)
}

fn form_get(svc: &Services, id: &str, what: &str) -> Answer {
    let f = form_of(svc, id)?;
    if what == "state" {
        return send(lock(&f).state(false));
    }
    svc.refresh_settings();
    let v = lock(&f).freshness(&svc.reader(), &svc.settings());
    send(v)
}

fn form_post(svc: &Services, req: &Request, id: &str, what: &str) -> Answer {
    match what {
        "filter" => {
            let d = req.json()?;
            let kw = match d.get("keyword") {
                None => "",
                Some(Value::String(s)) if s.chars().count() <= 1000 => s,
                _ => return Err(Fail::new(400, "検索文字列が正しくありません", "bad_keyword")),
            };
            let f = form_of(svc, id)?;
            let v = lock(&f).filter(kw);
            send(v)
        }
        "select" => {
            let d = req.json()?;
            let lb = ["1", "2"].iter().position(|x| *x == text_of(d.get("lb")));
            let (Some(lb), Some(i)) = (lb, d.get("index").and_then(Value::as_i64)) else {
                return Err(Fail::new(400, "選択内容が正しくありません", "bad_select"));
            };
            let f = form_of(svc, id)?;
            let r = lock(&f).select(lb, i);
            r.map_or_else(|e| Err(Fail { extra: json!({"number": 9}), ..Fail::new(422, e, "form_error") }), send)
        }
        "url-click" => send(lock(&*form_of(svc, id)?).url_click()),
        _ => send(json!({"ok": true, "removed": svc.forms.remove(id)})),
    }
}

fn clipboard(svc: &Services, req: &Request) -> Answer {
    let d = req.json()?;
    let text = match d.get("text") {
        None => "",
        Some(Value::String(s)) if s.chars().count() <= 10000 => s,
        _ => return Err(Fail::new(400, "文字列が正しくありません", "bad_text")),
    };
    let ok = os::set_clipboard(text);
    svc.applog.info(format!("[CopyToClipboard] サーバー側コピー {}", if ok { "成功" } else { "失敗" }));
    send(json!({"ok": ok}))
}

fn open_target(svc: &Services) -> Answer {
    let ok = os::shell_open(&svc.settings().target_url);
    svc.applog.info(format!("[OnLabel88Click] サーバー側で URL を開く {}", if ok { "成功" } else { "失敗" }));
    send(json!({"ok": ok}))
}

// ---------------------------------------------------------------------- マスタ整備: CSV
fn sheet_of(svc: &Services, id: &str) -> Result<Arc<Mutex<Session>>, Fail> {
    svc.maintenance.get(id).ok_or_else(|| Fail::new(404, "取込データが見つかりません。もう一度ファイルを取り込んでください。", "sheet_not_found"))
}
fn sheet_view(svc: &Services, s: &Session, mut v: Value) -> Answer {
    v["info"] = s.info();
    v["preview"] = s.preview(0, svc.maintenance.settings.preview_rows as usize);
    send(v)
}

fn sheet_load(svc: &Services, req: &Request) -> Answer {
    let d = req.json()?;
    let name = if truthy(d.get("filename")) { cut(text_of(d.get("filename")), 200) } else { "sheet.csv".into() };
    let low = name.to_lowercase();
    if !low.ends_with(".csv") && !low.ends_with(".txt") {
        return Err(Fail::new(400, "CSV ファイル（.csv）を指定してください", "bad_file"));
    }
    let b64 = base64::engine::GeneralPurpose::new(&base64::alphabet::STANDARD, base64::engine::GeneralPurposeConfig::new().with_decode_allow_trailing_bits(true));
    let data = b64.decode(text_of(d.get("data_b64"))).map_err(|_| Fail::new(400, "ファイルの送信内容が正しくありません", "bad_data"))?;
    let _job = svc.jobs.track("マスタ整備 取込");
    let s = svc.maintenance.load(&name, &data).map_err(|e| match e {
        LoadError::Bad(why) => {
            svc.record("整備取込", false, &why, json!({"file": name, "bytes": data.len()}));
            Fail::new(400, why, "bad_file")
        }
        LoadError::Internal(why) => Fail::new(500, why, "internal"),
    })?;
    let s = lock(&s);
    let i = s.info();
    svc.record("整備取込", true, "", json!({"file": name, "bytes": data.len(), "rows": i["rows"], "cols": i["cols"]}));
    sheet_view(svc, &s, json!({"ok": true}))
}

fn sheet_post(svc: &Services, req: &Request, id: &str, what: &str) -> Answer {
    let op = if what == "run" { text_of(req.json()?.get("op")) } else { String::new() };
    if what == "run" && op != "delete_rows" && op != "clean93" {
        return Err(Fail::new(400, "処理名が正しくありません", "bad_op"));
    }
    let s = sheet_of(svc, id)?;
    let mut s = lock(&s);
    match what {
        "run" => {
            let _job = svc.jobs.track(&format!("マスタ整備 {op}"));
            let r = svc.maintenance.run(&mut s, &op);
            svc.record("整備処理", r.message.is_some(), r.message.unwrap_or(""), json!({"op": op, "file": s.name}));
            sheet_view(svc, &s, json!({"ok": true, "op": op, "message": r.message, "exited_early": r.message.is_none(), "details": r.details}))
        }
        "reset" => {
            s.reset();
            sheet_view(svc, &s, json!({"ok": true}))
        }
        _ => {
            let _job = svc.jobs.track("マスタ整備 保存");
            match svc.maintenance.save(&mut s) {
                Ok(v) => {
                    svc.record("整備保存", true, "", json!({"path": v["path"]}));
                    ok_with(v)
                }
                Err(e) => {
                    svc.record("整備保存", false, &e.to_string(), json!({}));
                    Err(Fail::new(500, format!("保存できませんでした: {e}"), "save_failed"))
                }
            }
        }
    }
}

fn sheet_get(svc: &Services, req: &Request, id: &str, what: &str) -> Answer {
    let s = sheet_of(svc, id)?;
    let s = lock(&s);
    if what == "info" {
        return sheet_view(svc, &s, json!({"ok": true}));
    }
    let rows = svc.maintenance.settings.preview_rows;
    let limit = match req.query("limit") {
        None => rows.clamp(1, 2000),
        Some(_) => req.query_int("limit").map_or(rows, |n| n.clamp(1, 2000)),
    };
    send(json!({"ok": true, "preview": s.preview(req.query_int("offset").unwrap_or(0).max(0) as usize, limit as usize)}))
}

fn open_folder(svc: &Services) -> Answer {
    let dir = &svc.maintenance.output_dir;
    let _ = std::fs::create_dir_all(dir);
    let shown = dir.display().to_string();
    send(json!({"ok": os::shell_open(&shown), "folder": shown}))
}

fn maint_settings(svc: &Services) -> Answer {
    let m = &svc.maintenance.settings;
    send(json!({
        "ok": true, "output_dir": svc.maintenance.output_dir.display().to_string(), "engine": svc.engine.describe(), "duplicate_compare": m.duplicate_compare,
        "duplicate_scope": m.duplicate_scope, "narrow_mode": m.narrow_mode, "max_upload_mb": m.max_upload_mb,
    }))
}

// ---------------------------------------------------------------------- マスタ整備: データの場所と、よく使う№
fn path_info(svc: &Services) -> Value {
    svc.refresh_settings();
    let s = svc.settings();
    json!({
        "ok": true, "db_folder": s.db_folder, "db_file": s.db_file, "db_path": s.db_path(), "table_name": s.table_name,
        "data_source": s.data_source, "label": s.source_label(), "extensions": s.allowed_extensions(),
    })
}

fn valid_path(svc: &Services, d: &Map<String, Value>) -> Result<(String, String), Fail> {
    let bad = |m: String| Err(Fail::new(400, m, "bad_path"));
    let empty = "フォルダーとファイル名を入力してください".to_string();
    let (Some(folder), Some(name)) = (d.get("db_folder").and_then(Value::as_str), d.get("db_file").and_then(Value::as_str)) else { return bad(empty) };
    let (folder, name) = (folder.trim(), name.trim());
    if folder.is_empty() || name.is_empty() {
        return bad(empty);
    }
    let ng = |s: &str| s.chars().any(|c| (c as u32) < 0x20 || "<>\"|?*".contains(c));
    if folder.chars().count() > 500 || name.chars().count() > 200 || ng(folder) || ng(name) {
        return bad("パスに使えない文字が含まれています".into());
    }
    if name.contains(['\\', '/', ':']) {
        return bad("ファイル名にフォルダーを含めないでください".into());
    }
    let s = svc.settings();
    let ext = s.allowed_extensions();
    if !ext.iter().any(|e| name.to_lowercase().ends_with(e)) {
        return bad(format!("{} のファイル名は {} のどれかで終わるように指定してください", s.source_label(), ext.join(" / ")));
    }
    let tail = if folder.ends_with(['\\', '/']) { "" } else { "\\" };
    Ok((format!("{folder}{tail}"), name.into()))
}

fn db_path_test(svc: &Services, req: &Request) -> Answer {
    let (folder, name) = valid_path(svc, &req.json()?)?;
    let path = format!("{folder}{name}");
    let s = svc.settings();
    let p = path.clone();
    let exists = with_timeout(PROBE, move || std::path::Path::new(&p).exists());
    let mut v = json!({"ok": true, "db_path": path, "exists": exists, "data_source": s.data_source});
    if exists == Some(false) {
        v["connected"] = json!(false);
        v["error"] = json!("ファイルが見つかりません（またはフォルダーにアクセスできません）");
        return send(v);
    }
    let _job = svc.jobs.track("パスの接続確認");
    let shown = match svc.reader().read(&path, &s.table_name, true) {
        Ok(t) => {
            for (k, x) in [("connected", json!(true)), ("rows", json!(t.rows.len())), ("fields", json!(t.fields.len())), ("read_ms", json!(t.read_ms)), ("warnings", json!(t.warnings))] {
                v[k] = x;
            }
            "OK".to_string()
        }
        Err(e) => {
            let why = if e.number == -1 { e.description } else { format!("Err={} / {}", e.number, e.description) };
            v["connected"] = json!(false);
            v["error"] = json!(why);
            why
        }
    };
    svc.applog.info(format!("[パス設定] 接続確認 {path} → {shown}"));
    send(v)
}

/// coilmaster.json の一部を保存する。画面に出したあとで他の人が同じ項目を変えていたら保存しない
fn save_settings(svc: &Services, changes: Map<String, Value>, d: &Map<String, Value>) -> Result<String, Fail> {
    let keys: Vec<&String> = changes.keys().collect();
    let s = svc.settings();
    let old: Map<String, Value> = keys.iter().map(|k| {
        let v = match k.as_str() {
            "db_folder" => &s.db_folder,
            "db_file" => &s.db_file,
            _ => &s.filter_nos,
        };
        (k.to_string(), json!(v))
    }).collect();
    let expected = d.get("before").and_then(Value::as_object)
        .map(|b| changes.keys().filter_map(|k| b.get(k).map(|v| (k.clone(), v.clone()))).collect::<Map<_, _>>());
    match settings_file::update_json(&app::config_dir().join("coilmaster.json"), &changes, &svc.paths.backup, expected.as_ref()) {
        Ok(b) => {
            let b = b.display().to_string();
            svc.record("設定変更", true, "", json!({"keys": keys, "before": old, "after": changes, "backup": b}));
            svc.refresh_settings();
            Ok(b)
        }
        Err(SaveError::Conflict(k)) => {
            svc.record("設定変更", false, "他の人が先に変更していたため保存しませんでした", json!({"keys": k}));
            Err(Fail::new(409, "他の人（または別の画面）が先にこの設定を変更していました。最新の設定を表示し直しますので、内容を確かめてからもう一度保存してください。", "config_conflict"))
        }
        Err(SaveError::Busy) => {
            svc.record("設定変更", false, "他の PC が保存中のため保存しませんでした", json!({"keys": keys}));
            Err(Fail::new(409, "他の PC が設定を保存している最中です。少し待ってからもう一度保存してください。", "config_busy"))
        }
        Err(SaveError::Failed(e)) => Err(Fail::new(500, format!("設定ファイルに保存できませんでした（書き込み権限を確認してください）: {e}"), "save_failed")),
    }
}

fn db_path_save(svc: &Services, req: &Request) -> Answer {
    let d = req.json()?;
    let (folder, name) = valid_path(svc, &d)?;
    let before = svc.settings().db_path();
    let changes = Map::from_iter([("db_folder".to_string(), json!(folder)), ("db_file".to_string(), json!(name))]);
    let backup = save_settings(svc, changes, &d)?;
    svc.applog.info(format!("[パス設定] 変更 {before} → {}（変更前の設定: {backup}）", svc.settings().db_path()));
    let mut v = path_info(svc);
    v["before"] = json!(before);
    v["backup"] = json!(backup);
    send(v)
}

fn split_nos(text: &str) -> Vec<String> {
    text.split(|c: char| c.is_whitespace() || ('\x1c'..='\x1f').contains(&c) || matches!(c, ',' | '、' | '，')).filter(|s| !s.is_empty()).map(str::to_string).collect()
}

fn nos_get(svc: &Services) -> Answer {
    svc.refresh_settings();
    let raw = svc.settings().filter_nos.clone();
    send(json!({"ok": true, "nos": split_nos(&raw), "raw": raw}))
}

fn nos_check(svc: &Services, req: &Request) -> Answer {
    let nos = split_nos(&text_of(req.json()?.get("text")));
    let _job = svc.jobs.track("指定№の確認");
    let s = svc.settings();
    let t = svc.reader().read(&s.db_path(), &s.table_name, false)
        .map_err(|e| Fail::new(502, format!("データを読み込めません: {}{}", e.description, e.suffix()), "read_failed"))?;
    let eng = &svc.engine;
    let col = |name: &str| t.fields.iter().position(|f| eng.equals(f, name));
    let (Some(ci), Some(cn)) = (col("包装仕様書№"), col("納入先名")) else {
        return Err(Fail::new(422, "包装仕様マスタに「包装仕様書№」または「納入先名」の項目がありません", "no_field"));
    };
    let items: Vec<Value> = nos.iter().map(|no| {
        let hit = t.rows.iter().find(|r| eng.equals(&eng.trim(r[ci].as_deref().unwrap_or("")), no));
        json!({"no": no, "found": hit.is_some(), "nyu": hit.and_then(|r| r[cn].as_deref()).unwrap_or("")})
    }).collect();
    send(json!({"ok": true, "items": items}))
}

fn nos_save(svc: &Services, req: &Request) -> Answer {
    let d = req.json()?;
    let nos = split_nos(&text_of(d.get("text")));
    if nos.is_empty() {
        return Err(Fail::new(400, "包装仕様書№を 1 つ以上入力してください", "empty"));
    }
    if nos.len() > 500 || nos.iter().any(|n| n.chars().count() > 40) {
        return Err(Fail::new(400, "包装仕様書№の指定が正しくありません", "bad_nos"));
    }
    let backup = save_settings(svc, Map::from_iter([("filter_nos".to_string(), json!(nos.join(",")))]), &d)?;
    svc.applog.info(format!("[指定№] 変更 {} 件（変更前の設定: {backup}）", nos.len()));
    send(json!({"ok": true, "nos": nos, "raw": svc.settings().filter_nos, "backup": backup}))
}
