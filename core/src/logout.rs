//! ログの出力(日報複合ツールと同じ置き場所・名前の決まり)
//!
//! ```text
//! <ログの出力パス>\coilspec\coilspec_[種類_]<PC名>_<日付>.log / .jsonl
//!   未設定・届かないとき → %LOCALAPPDATA%\CoilPackagingSpec\logs\coilspec\ に同じ名前で
//! ```
//! - 書き込みは別の糸で。書けなくても止めない。書くたびに開いて閉じる
//! - 前の場所(logs\ 直下)の前の名前のログは、移さない・消さない・書かない。画面では読む
//! - 古いログを消すのは、このツールの、この PC 名のファイルだけ
use std::collections::HashSet;
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{channel, Receiver, Sender};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime};

use chrono::{DateTime, Local};
use regex::Regex;
use serde_json::{json, Map, Value};

use crate::app;
use crate::config::AppConfig;
use crate::pyjson;
use crate::table::{with_timeout, PROBE};

const KIND_RECORD: &str = "記録";
const LEGACY: [&str; 6] = ["app.log", "server.log", "monitor.log", "launcher.log", "launcher_vbs.log", "server_stdout.log"];

/// ログの種類(ファイル名に入る。"" は主なログ)
fn kind_of(logger: &str) -> &'static str {
    match logger {
        "app" => "",
        "server" => "サーバー",
        "monitor" => "接続監視",
        "launcher" => "起動",
        "stop" => "停止",
        _ => "その他",
    }
}

/// ファイル名に使えない文字を - にした PC 名
pub fn pc_name() -> String {
    let raw = std::env::var("COMPUTERNAME").ok().filter(|v| !v.is_empty()).unwrap_or_else(|| gethostname::gethostname().to_string_lossy().into_owned());
    safe_name(raw.split('.').next().unwrap_or(""), "UNKNOWN-PC")
}
pub fn safe_name(text: &str, default: &str) -> String {
    let re = Regex::new(r#"[\\/:*?"<>|\s]+"#).unwrap();
    let s = re.replace_all(text.trim(), "-").trim_matches(['-', '.']).to_string();
    if s.is_empty() { default.into() } else { s }
}

#[derive(Clone, Debug)]
pub struct LogFile {
    pub place: &'static str,
    pub path: PathBuf,
    pub name: String,
    pub kind: String,
    pub pc: String,
    pub date: String,
    pub size: u64,
    pub mtime: f64,
    pub own_pc: bool,
}

#[derive(Default)]
struct Reach {
    down_until: Option<Instant>,
    ready: bool,
    last_error: String,
    noted: HashSet<String>,
}

/// 書き先の決定と追記。失敗を外へ出さない
pub struct Destination {
    pub tool: String,
    pub output_dir: String,
    pub local_logs: PathBuf,
    pub local_dir: PathBuf,
    pub shared_dir: Option<PathBuf>,
    pub pc: String,
    retry: Duration,
    reach: Mutex<Reach>,
}

impl Destination {
    pub fn new(tool: &str, output_dir: &str, local_logs: &Path, retry_sec: f64, pc: &str) -> Destination {
        let out = output_dir.trim().to_string();
        Destination {
            tool: tool.into(), shared_dir: (!out.is_empty()).then(|| Path::new(&out).join(tool)), output_dir: out,
            local_logs: local_logs.into(), local_dir: local_logs.join(tool), pc: pc.into(),
            retry: Duration::from_secs_f64(retry_sec), reach: Mutex::default(),
        }
    }
    fn reach(&self) -> std::sync::MutexGuard<'_, Reach> {
        self.reach.lock().unwrap_or_else(|e| e.into_inner())
    }
    pub fn file_name(&self, kind: &str, ext: &str, day: &str) -> String {
        let kind = if kind.is_empty() { String::new() } else { format!("{kind}_") };
        format!("{}_{kind}{}_{day}.{ext}", self.tool, self.pc)
    }
    fn mark_down(&self, why: String) {
        let mut r = self.reach();
        r.down_until = Some(Instant::now() + self.retry);
        r.ready = false;
        r.last_error = why;
    }
    /// 出力パスに届けば、その中のこのツールのフォルダ。届かなければ、しばらくローカルを使う
    fn shared(&self) -> Option<&Path> {
        let dir = self.shared_dir.as_deref()?;
        {
            let r = self.reach();
            if r.down_until.is_some_and(|t| Instant::now() < t) {
                return None;
            }
            if r.ready {
                return Some(dir);
            }
        }
        // 出力パス自体は作らない(割り当て漏れなどで意図しない場所に作らないため)
        let root = PathBuf::from(&self.output_dir);
        match with_timeout(PROBE, move || root.is_dir()) {
            Some(true) => {}
            Some(false) => {
                self.mark_down(format!("出力パスがありません: {}", self.output_dir));
                return None;
            }
            None => {
                self.mark_down("出力パスに届きません".into());
                return None;
            }
        }
        match std::fs::create_dir(dir) {
            Err(e) if e.kind() != std::io::ErrorKind::AlreadyExists => {
                self.mark_down(format!("フォルダーを作れません: {e}"));
                None
            }
            _ => {
                self.reach().ready = true;
                Some(dir)
            }
        }
    }
    /// "shared" / "local" / ""(どこにも書けなかった)
    pub fn append(&self, kind: &str, ext: &str, day: &str, text: &str) -> &'static str {
        let name = self.file_name(kind, ext, day);
        if let Some(dir) = self.shared() {
            match write_to(&dir.join(&name), text) {
                Ok(()) => {
                    self.reach().noted.clear();
                    return "shared";
                }
                Err(e) => self.mark_down(format!("書き込めません: {e}")),
            }
        }
        self.append_local(&name, ext, text)
    }
    fn append_local(&self, name: &str, ext: &str, text: &str) -> &'static str {
        let mut note = String::new();
        if self.shared_dir.is_some() {
            let mut r = self.reach();
            if r.noted.insert(name.into()) && ext == "log" {
                note = format!("{} | NOTE  | 出力パスに書けないため、この端末のローカルに書きます（{}）\n", app::stamp(app::DATETIME), r.last_error);
            }
        }
        let done = std::fs::create_dir_all(&self.local_dir).and_then(|()| write_to(&self.local_dir.join(name), &(note + text)));
        match done {
            Ok(()) => "local",
            Err(e) => {
                self.reach().last_error = format!("ローカルにも書けません: {e}");
                ""
            }
        }
    }
    pub fn status(&self) -> Value {
        let shared = self.shared().is_some();
        let s = |p: &Path| p.display().to_string();
        json!({
            "tool_id": self.tool, "pc": self.pc, "output_dir": self.output_dir,
            "shared_dir": self.shared_dir.as_deref().map(s).unwrap_or_default(),
            "local_dir": s(&self.local_dir), "legacy_dir": s(&self.local_logs),
            "using": if shared { "shared" } else { "local" },
            "current_dir": s(self.shared_dir.as_deref().filter(|_| shared).unwrap_or(&self.local_dir)),
            "last_error": self.reach().last_error,
        })
    }
    fn name_re(&self, pc: Option<&str>) -> Regex {
        let pc = pc.map(regex::escape).unwrap_or_else(|| "[^_]+".into());
        Regex::new(&format!(r"^{}_(?:(.+)_)?({pc})_([0-9]{{8}})(?:_[0-9]{{6}})?\.(?:log|jsonl)$", regex::escape(&self.tool))).unwrap()
    }
    fn dirs(&self) -> Vec<(&'static str, PathBuf)> {
        let mut v: Vec<(&'static str, PathBuf)> = self.shared().map(|d| ("shared", d.to_path_buf())).into_iter().collect();
        v.push(("local", self.local_dir.clone()));
        v
    }
    /// このツールのログと、前の場所のログ。新しい順
    pub fn list(&self) -> Vec<LogFile> {
        let re = self.name_re(None);
        let old = Regex::new(r"^(app|server|monitor|launcher)\.log\.[0-9]+$").unwrap();
        let mut out = Vec::new();
        for (place, dir) in self.dirs().into_iter().chain([("legacy", self.local_logs.clone())]) {
            for e in std::fs::read_dir(&dir).into_iter().flatten().flatten() {
                let name = e.file_name().to_string_lossy().into_owned();
                let Ok(m) = e.metadata() else { continue };
                if !m.is_file() {
                    continue;
                }
                let time = m.modified().unwrap_or(SystemTime::UNIX_EPOCH);
                let mtime = time.duration_since(SystemTime::UNIX_EPOCH).unwrap_or_default().as_secs_f64();
                let (kind, pc, date) = if place == "legacy" {
                    if !LEGACY.contains(&name.as_str()) && !old.is_match(&name) {
                        continue;
                    }
                    ("前の場所".to_string(), self.pc.clone(), DateTime::<Local>::from(time).format("%Y%m%d").to_string())
                } else {
                    let Some(c) = re.captures(&name) else { continue };
                    (c.get(1).map(|k| k.as_str().to_string()).unwrap_or_default(), c[2].to_string(), c[3].to_string())
                };
                out.push(LogFile { place, path: e.path(), own_pc: pc == self.pc, name, kind, pc, date, size: m.len(), mtime });
            }
        }
        out.sort_by(|a, b| b.mtime.total_cmp(&a.mtime).then_with(|| b.name.cmp(&a.name)));
        out
    }
    /// 保存期間を過ぎた、このツール・この PC のログを消す
    pub fn cleanup(&self, days: i64) -> Vec<PathBuf> {
        if days <= 0 {
            return Vec::new();
        }
        let limit = (Local::now() - chrono::Duration::days(days)).format("%Y%m%d").to_string();
        let re = self.name_re(Some(&self.pc));
        let mut removed = Vec::new();
        for (_, dir) in self.dirs() {
            for e in std::fs::read_dir(dir).into_iter().flatten().flatten() {
                let name = e.file_name().to_string_lossy().into_owned();
                if re.captures(&name).is_some_and(|c| c[3] < limit[..]) && e.path().is_file() && std::fs::remove_file(e.path()).is_ok() {
                    removed.push(e.path());
                }
            }
        }
        removed
    }
}

fn write_to(path: &Path, text: &str) -> std::io::Result<()> {
    std::fs::OpenOptions::new().create(true).append(true).open(path)?.write_all(text.as_bytes())
}

struct Line {
    kind: &'static str,
    ext: &'static str,
    day: String,
    text: String,
}
enum Msg {
    Line(Line),
    Flush(Sender<()>),
}

/// 1 つの起動分のログ出力
pub struct Output {
    pub dest: Arc<Destination>,
    tx: Mutex<Option<Sender<Msg>>>,
    /// 書き終わっていない行(終わるときに共有が答えなければローカルへ書く)
    pending: Arc<Mutex<Vec<Line>>>,
    pub retention_days: i64,
    pub last_cleanup: Mutex<Value>,
    console: AtomicBool,
    level: u8,
}

fn rank(level: &str) -> u8 {
    match level {
        "DEBUG" => 0,
        "WARNING" => 2,
        "ERROR" | "CRITICAL" => 3,
        _ => 1,
    }
}

/// たまっている行を、同じファイルごとにまとめて書く
fn write_lines(lines: &[Line], mut put: impl FnMut(&Line, &str)) {
    let mut groups: Vec<(&Line, String)> = Vec::new();
    for l in lines {
        let t = format!("{}\n", l.text);
        match groups.iter_mut().find(|(g, _)| g.kind == l.kind && g.ext == l.ext && g.day == l.day) {
            Some((_, s)) => s.push_str(&t),
            None => groups.push((l, t)),
        }
    }
    for (g, s) in groups {
        put(g, &s);
    }
}

fn writer(rx: Receiver<Msg>, dest: Arc<Destination>, pending: Arc<Mutex<Vec<Line>>>) {
    while let Ok(first) = rx.recv() {
        let mut flushes = Vec::new();
        let mut got = Some(first);
        while let Some(m) = got {
            match m {
                Msg::Line(l) => pending.lock().unwrap().push(l),
                Msg::Flush(s) => flushes.push(s),
            }
            got = if flushes.is_empty() { rx.try_recv().ok() } else { None };
        }
        // 書いている間も pending に残し、close が時間切れのときに拾えるようにする
        let batch: Vec<Line> = pending.lock().unwrap().iter().map(|l| Line { kind: l.kind, ext: l.ext, day: l.day.clone(), text: l.text.clone() }).collect();
        write_lines(&batch, |g, s| {
            dest.append(g.kind, g.ext, &g.day, s);
        });
        let mut p = pending.lock().unwrap();
        let n = batch.len().min(p.len());
        p.drain(..n);
        drop(p);
        for f in flushes {
            let _ = f.send(());
        }
    }
}

impl Output {
    pub fn new(dest: Destination, retention_days: i64, level: &str) -> Arc<Output> {
        let dest = Arc::new(dest);
        let (tx, rx) = channel();
        let pending = Arc::new(Mutex::new(Vec::new()));
        let (d, p) = (dest.clone(), pending.clone());
        std::thread::spawn(move || writer(rx, d, p));
        Arc::new(Output {
            dest, tx: Mutex::new(Some(tx)), pending, retention_days, last_cleanup: Mutex::new(json!({})), console: AtomicBool::new(false), level: rank(level),
        })
    }
    pub fn from_config(cfg: &AppConfig, logs: &Path) -> Arc<Output> {
        Output::new(Destination::new(&cfg.log_tool_id, &cfg.log_output_dir, logs, cfg.log_shared_retry_sec, &pc_name()), cfg.log_retention_days, &cfg.log_level)
    }
    /// 診断のとき: 標準エラーにも出す
    pub fn set_console(&self, on: bool) {
        self.console.store(on, Ordering::SeqCst);
    }
    pub fn logger(self: &Arc<Self>, name: &'static str) -> Log {
        Log { name, out: Some(self.clone()) }
    }
    fn put(&self, kind: &'static str, ext: &'static str, text: String) {
        let line = Line { kind, ext, day: app::stamp("%Y%m%d"), text };
        let tx = self.tx.lock().unwrap_or_else(|e| e.into_inner());
        match tx.as_ref() {
            Some(t) => {
                let _ = t.send(Msg::Line(line));
            }
            None => {
                self.dest.append(kind, ext, &line.day, &format!("{}\n", line.text));
            }
        }
    }
    /// 書き終わるまで待つ
    pub fn flush(&self, limit: Duration) -> bool {
        let (s, r) = channel();
        let sent = self.tx.lock().unwrap_or_else(|e| e.into_inner()).as_ref().is_some_and(|t| t.send(Msg::Flush(s)).is_ok());
        !sent || r.recv_timeout(limit).is_ok()
    }
    /// 終わるとき。共有フォルダが答えず書き終わらない分は、ローカルに書く
    pub fn close(&self) {
        let done = self.flush(Duration::from_secs(5));
        if self.tx.lock().unwrap_or_else(|e| e.into_inner()).take().is_some() && !done {
            let rest = std::mem::take(&mut *self.pending.lock().unwrap());
            write_lines(&rest, |g, s| {
                self.dest.append_local(&self.dest.file_name(g.kind, g.ext, &g.day), g.ext, s);
            });
        }
    }
    /// 出来事の記録(1 行 1 件の JSON)
    pub fn record(&self, event: &str, ok: bool, message: &str, detail: Value) {
        let mut m = Map::new();
        m.insert("ts".into(), json!(app::stamp("%Y-%m-%dT%H:%M:%S")));
        m.insert("event".into(), json!(event));
        m.insert("ok".into(), json!(ok));
        m.insert("tool".into(), json!(self.dest.tool));
        m.insert("version".into(), json!(app::VERSION));
        m.insert("pc".into(), json!(self.dest.pc));
        let user = std::env::var("USERNAME").or_else(|_| std::env::var("USER")).unwrap_or_default();
        m.insert("user".into(), json!(user));
        m.insert("pid".into(), json!(std::process::id()));
        if !message.is_empty() {
            m.insert("message".into(), json!(message));
        }
        if detail.as_object().is_some_and(|d| !d.is_empty()) {
            m.insert("detail".into(), detail);
        }
        self.put(KIND_RECORD, "jsonl", pyjson::dumps(&Value::Object(m)));
    }
    pub fn cleanup(&self) -> usize {
        let n = self.dest.cleanup(self.retention_days).len();
        *self.last_cleanup.lock().unwrap() = json!({"at": app::stamp(app::DATETIME), "removed": n});
        n
    }
    pub fn status(&self) -> Value {
        let mut s = self.dest.status();
        s["retention_days"] = json!(self.retention_days);
        s["last_cleanup"] = self.last_cleanup.lock().unwrap().clone();
        s
    }
    /// 起動時と 1 日ごとに、古いログを片付ける
    pub fn start_cleanup(self: &Arc<Self>) {
        let me = self.clone();
        std::thread::spawn(move || loop {
            let n = me.cleanup();
            if n > 0 {
                me.logger("server").info(format!("保存期間（{} 日）を過ぎたこの端末のログを {n} 件削除しました", me.retention_days));
            }
            std::thread::sleep(Duration::from_secs(86400));
        });
    }
}

/// 1 つの種類のログの書き手
#[derive(Clone)]
pub struct Log {
    name: &'static str,
    out: Option<Arc<Output>>,
}
impl Log {
    /// 何も書かない(試験用)
    pub fn none() -> Log {
        Log { name: "", out: None }
    }
    fn write(&self, level: &str, text: &str) {
        let Some(out) = &self.out else { return };
        if rank(level) < out.level {
            return;
        }
        let line = format!("{} | {level:<5} | pid={} | {} | {text}", app::stamp(app::DATETIME), std::process::id(), self.name);
        if out.console.load(Ordering::SeqCst) {
            let _ = writeln!(std::io::stderr(), "{line}");
        }
        out.put(kind_of(self.name), "log", line);
    }
    pub fn info(&self, text: impl AsRef<str>) {
        self.write("INFO", text.as_ref());
    }
    pub fn warn(&self, text: impl AsRef<str>) {
        self.write("WARNING", text.as_ref());
    }
    pub fn error(&self, text: impl AsRef<str>) {
        self.write("ERROR", text.as_ref());
    }
}

/// ファイルの末尾 1MB を読む(Start.vbs の UTF-16 のログにも対応)
pub fn read_text(path: &Path, max: u64) -> std::io::Result<String> {
    let mut f = std::fs::File::open(path)?;
    let size = f.metadata()?.len();
    let start = size.saturating_sub(max);
    let mut head = Vec::new();
    Read::by_ref(&mut f).take(2).read_to_end(&mut head)?;
    f.seek(SeekFrom::Start(start))?;
    let mut raw = Vec::new();
    f.read_to_end(&mut raw)?;
    if head == b"\xff\xfe" || head == b"\xfe\xff" {
        let from = if start == 0 { 2 } else { (start % 2) as usize };
        let le = head[0] == 0xff;
        let u: Vec<u16> = raw[from..].chunks_exact(2).map(|b| if le { u16::from_le_bytes([b[0], b[1]]) } else { u16::from_be_bytes([b[0], b[1]]) }).collect();
        return Ok(String::from_utf16_lossy(&u));
    }
    let text = String::from_utf8_lossy(&raw).into_owned();
    let text = if start > 0 { text.split_once('\n').map(|(_, r)| r.to_string()).unwrap_or(text) } else { text };
    Ok(text.trim_start_matches('\u{feff}').to_string())
}

/// Python の str.splitlines と同じ行の分け方
pub fn split_lines(text: &str) -> Vec<&str> {
    let mut out = Vec::new();
    let mut rest = text;
    while !rest.is_empty() {
        match rest.char_indices().find(|(_, c)| matches!(c, '\n' | '\r' | '\x0b' | '\x0c' | '\x1c' | '\x1d' | '\x1e' | '\u{85}' | '\u{2028}' | '\u{2029}')) {
            Some((i, c)) => {
                out.push(&rest[..i]);
                let skip = if rest[i..].starts_with("\r\n") { 2 } else { c.len_utf8() };
                rest = &rest[i + skip..];
            }
            None => {
                out.push(rest);
                break;
            }
        }
    }
    out
}
