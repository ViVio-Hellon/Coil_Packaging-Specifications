//! 画面(ブラウザ)の接続の見張りと、自動で終わる判断。決まりは前の版と同じ。
//!
//! - 裏(非表示・凍結)に回った画面は、合図が止まっても切断とみなさない
//! - 「閉じた」合図の無いまま途絶えた画面は、silent_client_hold_sec の間は開いているとみなす
//! - スリープからの復帰(画面・サーバーのどちらで気付いても)のあとは猶予を置く
//! - 画面が 1 つも無い・処理中でない・猶予の外、が idle 分続いたら終わる
use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use chrono::{Local, TimeZone};
use serde_json::{json, Map, Value};

use crate::app;
use crate::config::MonitorConfig;
use crate::logout::Log;
use crate::pyjson::round1;

/// 見るだけの読込。途中で止めても何も失わない
pub const READING: &str = "包装仕様マスタ読込";

/// 実行中の処理(止めてよいかの判断に使う)
#[derive(Default)]
pub struct Jobs(Mutex<(u64, Vec<(u64, String, Instant)>)>);
pub struct Job<'a>(&'a Jobs, u64);
impl Jobs {
    pub fn track(&self, name: &str) -> Job<'_> {
        let mut j = self.0.lock().unwrap_or_else(|e| e.into_inner());
        j.0 += 1;
        let id = j.0;
        j.1.push((id, name.into(), Instant::now()));
        Job(self, id)
    }
    pub fn count(&self) -> usize {
        self.0.lock().unwrap_or_else(|e| e.into_inner()).1.len()
    }
    pub fn snapshot(&self) -> Vec<Value> {
        self.0.lock().unwrap_or_else(|e| e.into_inner()).1.iter()
            .map(|(id, name, at)| json!({"id": id, "name": name, "elapsed_sec": round1(at.elapsed().as_secs_f64())})).collect()
    }
}
/// 画面の出入り。「閉じた」と前後して届く合図で、閉じた画面を数え直さないために覚えておく。
///
/// 画面の合図には通し番号(seq)と、ページを離れる途中か(leaving)が付く。「閉じた」より新しく、離れる途中でもない
/// 合図だけが「本当に戻ってきた」印になる。番号の無い合図は、表に出ているものだけを戻ってきたとみなす。
#[derive(Default)]
pub struct Visits {
    closed: Vec<(String, i64)>,
    live: HashMap<String, i64>,
    /// 閉じた画面が持っていた、取り込んだ CSV の番号(ほかの画面が引き継いだら外す)
    left: Vec<String>,
    /// 画面を渡したが、まだ最初の知らせが来ていない
    served: Option<Instant>,
}
impl Visits {
    /// この合図を受けてよいか。false なら、閉じた画面の遅れて届いた合図なので捨てる
    pub fn accept(&mut self, id: &str, seq: Option<i64>, away: bool) -> bool {
        if let Some(k) = self.closed.iter().position(|(c, _)| c == id) {
            if away || seq.is_some_and(|n| n <= self.closed[k].1) {
                return false;
            }
            self.closed.remove(k);
        }
        if let (Some(n), false) = (seq, away) {
            let v = self.live.entry(id.into()).or_insert(n);
            *v = n.max(*v);
        }
        true
    }
    /// 「閉じた」を受けた。戻ってきた合図が先に届いていたら false
    pub fn close(&mut self, id: &str, seq: Option<i64>, sheet: &str) -> bool {
        if seq.is_some_and(|n| self.live.get(id).is_some_and(|l| *l > n)) {
            return false;
        }
        self.live.remove(id);
        self.closed.retain(|(c, _)| c != id);
        self.closed.push((id.into(), seq.unwrap_or(0)));
        let over = self.closed.len().saturating_sub(500);
        self.closed.drain(..over);
        if !sheet.is_empty() && !self.left.iter().any(|s| s == sheet) {
            self.left.push(sheet.into());
        }
        true
    }
    pub fn serve(&mut self) {
        self.served = Some(Instant::now());
    }
    /// 開いた画面から知らせが来た
    pub fn arrive(&mut self, sheet: &str) {
        self.served = None;
        self.left.retain(|s| s != sheet);
    }
    pub fn waiting(&self) -> bool {
        self.served.is_some_and(|t| t.elapsed() < Duration::from_secs(10))
    }
    pub fn left(&self) -> Vec<String> {
        self.left.clone()
    }
}

impl Drop for Job<'_> {
    fn drop(&mut self) {
        self.0 .0.lock().unwrap_or_else(|e| e.into_inner()).1.retain(|(id, _, _)| *id != self.1);
    }
}

#[derive(Clone, Copy, PartialEq, Debug)]
enum State {
    Active,
    Background,
    Lost,
}
impl State {
    fn name(self) -> &'static str {
        match self {
            State::Active => "active",
            State::Background => "background",
            State::Lost => "lost",
        }
    }
}

struct Client {
    id: String,
    page: String,
    state: State,
    seen_mono: f64,
    seen_wall: f64,
    background_since: Option<f64>,
    last_event: String,
    heartbeats: u64,
    lost_since: Option<f64>,
    hold_expired: bool,
    events: Vec<String>,
    /// 保存していない変更があるか(画面からの知らせ)
    dirty: bool,
    /// この画面のタブが持つ、取り込んだ CSV の番号
    sheet: String,
}

pub trait Clock: Send + Sync {
    fn wall(&self) -> f64;
    fn mono(&self) -> f64;
}
pub struct RealClock(Instant);
impl Default for RealClock {
    fn default() -> Self {
        RealClock(Instant::now())
    }
}
impl Clock for RealClock {
    fn wall(&self) -> f64 {
        std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap_or_default().as_secs_f64()
    }
    fn mono(&self) -> f64 {
        self.0.elapsed().as_secs_f64()
    }
}

struct Inner {
    clients: Vec<Client>,
    idle_since: Option<f64>,
    grace_until: f64,
    last_tick: Option<(f64, f64)>,
    exit_requested: bool,
    events: Vec<Value>,
}

pub struct Monitor {
    pub cfg: MonitorConfig,
    pub jobs: Arc<Jobs>,
    log: Log,
    clock: Box<dyn Clock>,
    visits: Mutex<Visits>,
    inner: Mutex<Inner>,
}

pub const BACKGROUND: [&str; 4] = ["background", "hidden", "freeze", "pagehide-persisted"];
const FOREGROUND: [&str; 7] = ["foreground", "visible", "resume", "page-resume", "pageshow", "online", "sleep-resume"];
const RESUME: [&str; 5] = ["resume", "page-resume", "pageshow", "online", "sleep-resume"];

fn local(wall: f64, fmt: &str) -> String {
    Local.timestamp_opt(wall as i64, 0).single().map(|t| t.format(fmt).to_string()).unwrap_or_default()
}
fn head(id: &str) -> String {
    id.chars().take(8).collect()
}

impl Monitor {
    pub fn new(cfg: MonitorConfig, jobs: Arc<Jobs>, log: Log, clock: Box<dyn Clock>) -> Monitor {
        let start = clock.mono();
        Monitor {
            cfg, jobs, log, clock, visits: Mutex::default(),
            inner: Mutex::new(Inner { clients: Vec::new(), idle_since: Some(start), grace_until: 0.0, last_tick: None, exit_requested: false, events: Vec::new() }),
        }
    }
    fn lock(&self) -> std::sync::MutexGuard<'_, Inner> {
        self.inner.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// 画面の出入りの記録。合図を 1 つずつ順に扱うため、扱い終えるまで握っておく
    pub fn visits(&self) -> std::sync::MutexGuard<'_, Visits> {
        self.visits.lock().unwrap_or_else(|e| e.into_inner())
    }

    fn note(&self, i: &mut Inner, kind: &str, detail: Value) {
        let mut m = Map::new();
        m.insert("at".into(), json!(local(self.clock.wall(), app::DATETIME)));
        m.insert("kind".into(), json!(kind));
        if let Value::Object(d) = detail {
            m.extend(d);
        }
        i.events.push(Value::Object(m));
        let over = i.events.len().saturating_sub(50);
        i.events.drain(..over);
    }

    fn set_state(&self, c: &mut Client, to: State, why: &str) {
        if c.state == to {
            return;
        }
        let from = c.state;
        c.state = to;
        match to {
            State::Background => c.background_since = Some(self.clock.wall()),
            State::Active => c.background_since = None,
            State::Lost => {}
        }
        c.lost_since = (to == State::Lost).then(|| self.clock.mono());
        c.hold_expired = false;
        self.log.info(format!("クライアント状態 {}: {} → {}（{why}）", head(&c.id), from.name(), to.name()));
        if to == State::Lost && self.cfg.silent_client_hold_sec > 0 {
            self.log.info(format!("  閉じた合図が無いため、画面は開いているものとみなし最長 {:.1} 時間は自動終了しません", self.cfg.silent_client_hold_sec as f64 / 3600.0));
        }
    }

    /// 画面を探し、無ければ加える。合図の時刻も新しくする
    fn touch(&self, i: &mut Inner, id: &str, page: &str, hidden: bool) -> usize {
        let (m, w) = (self.clock.mono(), self.clock.wall());
        if let Some(k) = i.clients.iter().position(|c| c.id == id) {
            i.clients[k].seen_mono = m;
            i.clients[k].seen_wall = w;
            return k;
        }
        let state = if hidden { State::Background } else { State::Active };
        i.clients.push(Client {
            id: id.into(), page: page.into(), state, seen_mono: m, seen_wall: w, background_since: hidden.then_some(w),
            last_event: "register".into(), heartbeats: 0, lost_since: None, hold_expired: false, events: Vec::new(), dirty: false, sheet: String::new(),
        });
        i.idle_since = None;
        self.log.info(format!("クライアント登録 {} page={page} state={}", head(id), state.name()));
        i.clients.len() - 1
    }

    /// 保存していない変更の知らせ(どの合図にも付いてくる)
    pub fn report_dirty(&self, id: &str, dirty: bool, sheet: &str) {
        if let Some(c) = self.lock().clients.iter_mut().find(|c| c.id == id) {
            c.dirty = dirty;
            c.sheet = sheet.into();
        }
    }
    /// 開いている画面の (保存していない変更があるか, 取り込んだ CSV の番号)
    pub fn open_pages(&self) -> Vec<(bool, String)> {
        let i = self.lock();
        let now = self.clock.mono();
        // 閉じた合図の無いまま途切れた画面: 最後が裏なら開いているとみなし、表なら 3 分まで(連携契約 v1 §10)
        let open = |c: &&Client| c.state != State::Lost || (self.held(c, now) && (c.background_since.is_some() || now - c.seen_mono < 180.0));
        i.clients.iter().filter(open).map(|c| (c.dirty, c.sheet.clone())).collect()
    }

    /// 途切れたものも含めて、閉じたと分かっていない画面の (保存していない変更があるか, 取り込んだ CSV の番号)
    pub fn known_pages(&self) -> Vec<(bool, String)> {
        self.lock().clients.iter().map(|c| (c.dirty, c.sheet.clone())).collect()
    }

    pub fn register(&self, id: &str, page: &str, hidden: bool) -> Value {
        let mut i = self.lock();
        let k = self.touch(&mut i, id, page, hidden);
        i.clients[k].last_event = "register".into();
        json!({"ok": true, "client_state": i.clients[k].state.name()})
    }

    pub fn heartbeat(&self, id: &str, page: &str, hidden: bool, reason: &str) -> Value {
        let mut i = self.lock();
        let known = i.clients.iter().any(|c| c.id == id);
        let k = self.touch(&mut i, id, page, hidden);
        let c = &mut i.clients[k];
        c.heartbeats += 1;
        if hidden {
            self.set_state(c, State::Background, "心拍(hidden)");
        } else {
            self.set_state(c, State::Active, "心拍(visible)");
        }
        c.last_event = format!("heartbeat:{}", if reason.is_empty() { "timer" } else { reason });
        json!({"ok": true, "client_state": c.state.name(), "registered": !known})
    }

    /// visibility は "hidden" / "visible" / ""(付いていない)
    pub fn signal(&self, id: &str, event: &str, visibility: &str, page: &str, detail: &Map<String, Value>) -> Value {
        let event = event.trim().to_lowercase();
        let ev = event.as_str();
        let mut i = self.lock();
        if ev == "closed" {
            let before = i.clients.len();
            i.clients.retain(|c| c.id != id);
            let known = i.clients.len() < before;
            let why = detail.get("reason").and_then(Value::as_str).unwrap_or("pagehide");
            self.log.info(format!("クライアント終了 {}（{why}）", head(id)));
            self.note(&mut i, "closed", json!({"client": head(id)}));
            if !i.clients.iter().any(|c| c.state != State::Lost) {
                i.idle_since = Some(self.clock.mono());
            }
            return json!({"ok": true, "known": known});
        }
        let background = BACKGROUND.contains(&ev);
        let k = self.touch(&mut i, id, page, if visibility.is_empty() { background } else { visibility == "hidden" });
        let hms = local(self.clock.wall(), "%H:%M:%S");
        let c = &mut i.clients[k];
        c.last_event = event.clone();
        c.events.push(format!("{hms} {ev}"));
        let over = c.events.len().saturating_sub(20);
        c.events.drain(..over);
        if background {
            self.set_state(c, State::Background, &format!("信号:{ev}"));
            self.note(&mut i, "background", json!({"client": head(id), "event": ev}));
        } else if FOREGROUND.contains(&ev) {
            if visibility == "hidden" {
                self.set_state(c, State::Background, &format!("信号:{ev}(非表示のまま)"));
            } else {
                self.set_state(c, State::Active, &format!("信号:{ev}"));
            }
            if RESUME.contains(&ev) {
                let truthy = |v: &&Value| !matches!(v, Value::Null | Value::Bool(false)) && v.as_f64() != Some(0.0) && v.as_str() != Some("");
                let gap = detail.get("gap_ms").filter(truthy).or_else(|| detail.get("away_ms")).cloned().unwrap_or(Value::Null);
                self.begin_grace(&mut i, &format!("ブラウザー復帰({ev})"), gap);
            }
            self.note(&mut i, "foreground", json!({"client": head(id), "event": ev}));
        } else {
            self.log.info(format!("未知の信号 {ev} from {}", head(id)));
        }
        json!({"ok": true, "client_state": i.clients[k].state.name()})
    }

    fn begin_grace(&self, i: &mut Inner, why: &str, gap: Value) {
        let now = self.clock.mono();
        i.grace_until = i.grace_until.max(now + self.cfg.resume_grace_sec as f64);
        for c in i.clients.iter_mut() {
            c.seen_mono = c.seen_mono.max(now); // 眠っていた間を途絶に数えない
            if c.state == State::Lost {
                self.set_state(c, State::Active, "復帰猶予で再判定");
            }
        }
        if i.idle_since.is_some() {
            i.idle_since = Some(now);
        }
        let shown = if gap.is_null() { "None".to_string() } else { gap.to_string() };
        self.log.info(format!("復帰を検知: {why}（猶予 {} 秒）gap={shown}", self.cfg.resume_grace_sec));
        self.note(i, "resume", json!({"reason": why, "gap_ms": gap}));
    }

    fn held(&self, c: &Client, now: f64) -> bool {
        let hold = self.cfg.silent_client_hold_sec as f64;
        hold > 0.0 && c.lost_since.is_some_and(|t| now - t < hold)
    }

    /// (いる画面の数, 裏の数, 途絶したが開いているとみなす数, 終わらない理由)
    fn counts(&self, i: &Inner, now: f64) -> (usize, usize, usize, Vec<&'static str>) {
        let present = i.clients.iter().filter(|c| c.state != State::Lost).count();
        let back = i.clients.iter().filter(|c| c.state == State::Background).count();
        let held = i.clients.iter().filter(|c| self.held(c, now)).count();
        let mut why = Vec::new();
        for (on, name) in [(back > 0, "background_client"), (held > 0, "silent_client"), (now < i.grace_until, "resume_grace"), (self.jobs.count() > 0, "jobs_running")] {
            if on {
                why.push(name);
            }
        }
        (present, back, held, why)
    }

    pub fn tick(&self) -> (Value, Option<String>) {
        self.tick_with(false)
    }
    /// 見回り 1 回分。終わるべきなら理由も返す。unsaved は、保存していないものがあるか(あれば終わらない)
    pub fn tick_with(&self, unsaved: bool) -> (Value, Option<String>) {
        let mut guard = self.lock();
        let i = &mut *guard;
        let (m, w) = (self.clock.mono(), self.clock.wall());
        let mut slept = false;
        if let Some((lm, lw)) = i.last_tick {
            let gap = (m - lm).max(w - lw);
            if gap - self.cfg.watchdog_interval_sec > self.cfg.sleep_gap_threshold_sec as f64 {
                slept = true;
                self.begin_grace(i, &format!("サーバー側でスリープ/停止からの復帰（{gap:.0} 秒の空白）"), json!((gap * 1000.0) as i64));
            }
        }
        i.last_tick = Some((m, w));
        if m >= i.grace_until {
            let mut notes = Vec::new();
            let hold = self.cfg.silent_client_hold_sec as f64;
            i.clients.retain_mut(|c| {
                let silence = m - c.seen_mono;
                match c.state {
                    State::Active if silence > self.cfg.foreground_timeout_sec as f64 => {
                        self.set_state(c, State::Lost, &format!("心拍途絶 {silence:.0} 秒"));
                        notes.push(("lost", json!({"client": head(&c.id), "silence": silence.round_ties_even() as i64})));
                    }
                    State::Background if self.cfg.background_timeout_sec > 0 && silence > self.cfg.background_timeout_sec as f64 => {
                        self.set_state(c, State::Lost, &format!("バックグラウンド上限 {silence:.0} 秒"));
                    }
                    State::Lost => {
                        let lost = m - c.lost_since.unwrap_or(m);
                        if hold > 0.0 && !c.hold_expired && lost >= hold {
                            c.hold_expired = true;
                            self.log.info(format!("心拍が途絶えた画面 {} は {:.1} 時間戻らないため、閉じたものとみなします", head(&c.id), lost / 3600.0));
                            notes.push(("silent_expired", json!({"client": head(&c.id), "lost_sec": lost.round_ties_even() as i64})));
                        }
                        return lost <= hold.max(self.cfg.lost_client_retention_sec as f64);
                    }
                    _ => {}
                }
                true
            });
            for (k, d) in notes {
                self.note(i, k, d);
            }
        }
        let (present, back, held, mut why) = self.counts(i, m);
        if unsaved {
            why.push("unsaved");
        }
        let running = self.jobs.count();
        if present > 0 || running > 0 || held > 0 || unsaved {
            i.idle_since = None;
        } else if i.idle_since.is_none() {
            i.idle_since = Some(m);
            self.log.info("接続中のブラウザーが無くなりました（空き判定開始）");
        }
        let idle = i.idle_since.map_or(0.0, |t| m - t);
        let exit = self.cfg.auto_exit_enabled && !i.exit_requested && i.idle_since.is_some() && why.is_empty()
            && idle >= self.cfg.auto_exit_idle_minutes * 60.0;
        let decision = json!({
            "sleep_detected": slept, "present": present, "background": back, "silent": held, "running_jobs": running,
            "suppress": why, "idle_sec": round1(idle), "should_exit": exit,
        });
        let reason = exit.then(|| {
            i.exit_requested = true;
            let r = format!("自動終了: ブラウザー接続なしが {:.0} 分継続", idle / 60.0);
            self.log.info(&r);
            self.note(i, "auto_exit", json!({"idle_sec": idle.round_ties_even() as i64}));
            r
        });
        (decision, reason)
    }

    pub fn status(&self) -> Value {
        let i = self.lock();
        let now = self.clock.mono();
        let (present, _, held, why) = self.counts(&i, now);
        let t = |w: f64| local(w, app::DATETIME);
        json!({
            "clients": i.clients.iter().map(|c| json!({
                "client_id": c.id, "page": c.page, "state": c.state.name(), "silence_sec": round1(now - c.seen_mono), "last_seen": t(c.seen_wall),
                "background_since": c.background_since.map(t), "last_event": c.last_event, "heartbeats": c.heartbeats,
                "recent_events": c.events[c.events.len().saturating_sub(8)..],
            })).collect::<Vec<_>>(),
            "present": present, "silent": held, "silent_client_hold_sec": self.cfg.silent_client_hold_sec,
            "idle_sec": round1(i.idle_since.map_or(0.0, |x| now - x)),
            "auto_exit_enabled": self.cfg.auto_exit_enabled, "auto_exit_idle_minutes": self.cfg.auto_exit_idle_minutes,
            "grace_remaining_sec": round1((i.grace_until - now).max(0.0)), "suppress": why, "jobs": self.jobs.snapshot(),
            "events": i.events[i.events.len().saturating_sub(20)..],
        })
    }
}
