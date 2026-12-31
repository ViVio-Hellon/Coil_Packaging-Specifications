//! 設定ファイル(config\*.json)の読込と検証。文言・既定値は前の版と同じ。
//! 前の版の app_config.json にある host / port などの待ち受けの項目は読まない(ポート0だけを使う)。
use std::path::PathBuf;

use serde_json::{Map, Value};

use crate::app;

#[derive(Debug, Clone)]
pub struct ConfigError {
    pub path: PathBuf,
    pub message: String,
}
impl std::fmt::Display for ConfigError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}: {}", self.path.display(), self.message)
    }
}

type Obj = Map<String, Value>;

/// 1 つの設定ファイル(エラーにパスを付ける)
struct File {
    path: PathBuf,
    data: Obj,
}

impl File {
    fn load(name: &str) -> Result<File, ConfigError> {
        let path = app::config_dir().join(name);
        let err = |m: String| ConfigError { path: path.clone(), message: m };
        let raw = match std::fs::read(&path) {
            Ok(b) => b,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Err(err("設定ファイルが見つかりません".into())),
            Err(e) => return Err(err(format!("設定ファイルを読めません（{e}）"))),
        };
        match serde_json::from_slice::<Value>(strip_bom(&raw)) {
            Ok(Value::Object(data)) => Ok(File { path, data }),
            Ok(_) => Err(err("最上位はオブジェクト（{ }）である必要があります".into())),
            Err(e) => Err(err(format!("JSONの形式が正しくありません（{}行 {}列）", e.line(), e.column()))),
        }
    }
    fn bad<T>(&self, m: impl Into<String>) -> Result<T, ConfigError> {
        Err(ConfigError { path: self.path.clone(), message: m.into() })
    }
    fn section(&self, key: &str) -> Result<Obj, ConfigError> {
        match self.data.get(key) {
            None => Ok(Obj::new()),
            Some(Value::Object(m)) => Ok(m.clone()),
            Some(_) => self.bad(format!("{key} はオブジェクトで指定してください")),
        }
    }
    // app_config.json の型の確かめ方
    fn str_of(&self, m: &Obj, key: &str, default: &str) -> Result<String, ConfigError> {
        match m.get(key) {
            None => Ok(default.into()),
            Some(Value::String(s)) => Ok(s.clone()),
            Some(_) => self.bad(format!("{key} の型が正しくありません（str を指定）")),
        }
    }
    fn int_of(&self, m: &Obj, key: &str, default: i64) -> Result<i64, ConfigError> {
        match m.get(key) {
            None => Ok(default),
            Some(Value::Bool(_)) => self.bad(format!("{key} は整数で指定してください")),
            Some(v) => v.as_i64().map_or_else(|| self.bad(format!("{key} の型が正しくありません（int を指定）")), Ok),
        }
    }
    fn float_of(&self, m: &Obj, key: &str, default: f64) -> Result<f64, ConfigError> {
        match m.get(key) {
            None => Ok(default),
            Some(Value::Number(n)) => Ok(n.as_f64().unwrap_or(default)),
            Some(_) => self.bad(format!("{key} の型が正しくありません（float を指定）")),
        }
    }
    fn bool_of(&self, m: &Obj, key: &str, default: bool) -> Result<bool, ConfigError> {
        match m.get(key) {
            None => Ok(default),
            Some(Value::Bool(b)) => Ok(*b),
            Some(_) => self.bad(format!("{key} の型が正しくありません（bool を指定）")),
        }
    }
    // 業務の設定の型の確かめ方
    fn text(&self, key: &str, default: Option<&str>, allow_empty: bool) -> Result<String, ConfigError> {
        let v = match (self.data.get(key), default) {
            (Some(Value::String(s)), _) => s.clone(),
            (None, Some(d)) => d.to_string(),
            _ => return self.bad(format!("{key} は文字列で指定してください")),
        };
        if v.is_empty() && !allow_empty {
            return self.bad(format!("{key} が空です"));
        }
        Ok(v)
    }
    fn one_of(&self, key: &str, default: &str, choices: &[&str], message: &str) -> Result<String, ConfigError> {
        let v = self.text(key, Some(default), false)?;
        if choices.contains(&v.as_str()) { Ok(v) } else { self.bad(message) }
    }
    fn number(&self, m: &Obj, key: &str, default: f64) -> Result<f64, ConfigError> {
        match m.get(key) {
            None => Ok(default),
            Some(Value::Number(n)) if n.as_f64().unwrap_or(-1.0) >= 0.0 => Ok(n.as_f64().unwrap_or(default)),
            Some(_) => self.bad(format!("{key} は 0 以上の数で指定してください")),
        }
    }
}

pub fn strip_bom(raw: &[u8]) -> &[u8] {
    raw.strip_prefix(b"\xef\xbb\xbf").unwrap_or(raw)
}

// ---------------------------------------------------------------------- app_config.json
#[derive(Clone, Debug)]
pub struct MonitorConfig {
    pub heartbeat_interval_sec: i64,
    pub hidden_heartbeat_interval_sec: i64,
    pub foreground_timeout_sec: i64,
    /// 0 = 裏にある間は心拍が止まっても失効させない
    pub background_timeout_sec: i64,
    pub auto_exit_enabled: bool,
    pub auto_exit_idle_minutes: f64,
    pub resume_grace_sec: i64,
    pub sleep_gap_threshold_sec: i64,
    pub watchdog_interval_sec: f64,
    pub lost_client_retention_sec: i64,
    /// 「閉じた」合図の無いまま途絶えた画面を、開いているとみなす時間。0 = みなさない
    pub silent_client_hold_sec: i64,
}
impl Default for MonitorConfig {
    fn default() -> Self {
        MonitorConfig {
            heartbeat_interval_sec: 15, hidden_heartbeat_interval_sec: 60, foreground_timeout_sec: 120, background_timeout_sec: 0,
            auto_exit_enabled: true, auto_exit_idle_minutes: 30.0, resume_grace_sec: 300, sleep_gap_threshold_sec: 30,
            watchdog_interval_sec: 5.0, lost_client_retention_sec: 3600, silent_client_hold_sec: 43200,
        }
    }
}
impl MonitorConfig {
    pub fn to_client(&self) -> Value {
        serde_json::json!({
            "heartbeat_ms": self.heartbeat_interval_sec * 1000,
            "hidden_heartbeat_ms": self.hidden_heartbeat_interval_sec * 1000,
            "sleep_gap_ms": self.sleep_gap_threshold_sec * 1000,
        })
    }
}

#[derive(Clone, Debug)]
pub struct AppConfig {
    pub app_name: String,
    pub log_level: String,
    pub log_tool_id: String,
    pub log_output_dir: String,
    pub log_retention_days: i64,
    pub log_shared_retry_sec: f64,
    pub monitor: MonitorConfig,
}

pub fn tool_id_ok(id: &str) -> bool {
    let mut c = id.chars();
    c.next().is_some_and(|x| x.is_ascii_lowercase()) && c.all(|x| x.is_ascii_lowercase() || x.is_ascii_digit())
}

pub fn load_app() -> Result<AppConfig, ConfigError> {
    let f = File::load("app_config.json")?;
    let app_name = f.str_of(&f.data, "app_name", app::APP_ID)?;
    let l = f.section("logging")?;
    let cfg_level = f.str_of(&l, "level", "INFO")?.to_uppercase();
    let tool = f.str_of(&l, "tool_id", "coilspec")?;
    let out = f.str_of(&l, "output_dir", "")?.trim().to_string();
    let days = f.int_of(&l, "retention_days", 90)?;
    let retry = f.float_of(&l, "shared_retry_sec", 60.0)?;
    if !tool_id_ok(&tool) {
        return f.bad("logging.tool_id は半角英小文字（2 文字目以降は数字も可）で指定してください");
    }
    if days < 0 || retry <= 0.0 {
        return f.bad("logging.retention_days は 0 以上、shared_retry_sec は正の数で指定してください");
    }
    let m = f.section("monitor")?;
    let d = MonitorConfig::default();
    let monitor = MonitorConfig {
        heartbeat_interval_sec: f.int_of(&m, "heartbeat_interval_sec", d.heartbeat_interval_sec)?,
        hidden_heartbeat_interval_sec: f.int_of(&m, "hidden_heartbeat_interval_sec", d.hidden_heartbeat_interval_sec)?,
        foreground_timeout_sec: f.int_of(&m, "foreground_timeout_sec", d.foreground_timeout_sec)?,
        background_timeout_sec: f.int_of(&m, "background_timeout_sec", d.background_timeout_sec)?,
        auto_exit_enabled: f.bool_of(&m, "auto_exit_enabled", d.auto_exit_enabled)?,
        auto_exit_idle_minutes: f.float_of(&m, "auto_exit_idle_minutes", d.auto_exit_idle_minutes)?,
        resume_grace_sec: f.int_of(&m, "resume_grace_sec", d.resume_grace_sec)?,
        sleep_gap_threshold_sec: f.int_of(&m, "sleep_gap_threshold_sec", d.sleep_gap_threshold_sec)?,
        watchdog_interval_sec: f.float_of(&m, "watchdog_interval_sec", d.watchdog_interval_sec)?,
        lost_client_retention_sec: f.int_of(&m, "lost_client_retention_sec", d.lost_client_retention_sec)?,
        silent_client_hold_sec: f.int_of(&m, "silent_client_hold_sec", d.silent_client_hold_sec)?,
    };
    if monitor.heartbeat_interval_sec < 1 || monitor.foreground_timeout_sec <= monitor.heartbeat_interval_sec {
        return f.bad("foreground_timeout_sec は heartbeat_interval_sec より大きくしてください");
    }
    if monitor.background_timeout_sec < 0 || monitor.watchdog_interval_sec <= 0.0 || monitor.silent_client_hold_sec < 0 {
        return f.bad("monitor の値が正しくありません");
    }
    Ok(AppConfig {
        app_name, log_level: cfg_level, log_tool_id: tool, log_output_dir: out, log_retention_days: days,
        log_shared_retry_sec: retry, monitor,
    })
}

// ---------------------------------------------------------------------- coilmaster.json
#[derive(Clone, Debug, PartialEq)]
pub struct CoilSettings {
    /// sqlite / access / dump_file(開発用)
    pub data_source: String,
    pub db_folder: String,
    pub db_file: String,
    pub table_name: String,
    pub provider: String,
    pub target_url: String,
    pub filter_nos: String,
    pub dump_file: PathBuf,
    pub cscript_paths: Vec<String>,
    pub cscript_timeout_sec: i64,
    /// selected_row / vba_raw_index(VBA の不具合を再現。照合用)
    pub lb1_index_mode: String,
    pub search_fields: Vec<String>,
    pub data_cache_minutes: f64,
    pub sqlite_busy_timeout_sec: f64,
    pub sqlite_retries: i64,
    pub sqlite_retry_wait_sec: f64,
    pub freshness_check_sec: i64,
}

impl CoilSettings {
    pub fn source_label(&self) -> &'static str {
        match self.data_source.as_str() {
            "sqlite" => "SQLite",
            "access" => "Access",
            _ => "開発用ファイル",
        }
    }
    pub fn allowed_extensions(&self) -> &'static [&'static str] {
        match self.data_source.as_str() {
            "sqlite" => &[".sqlite3", ".sqlite", ".db"],
            "access" => &[".accdb", ".mdb"],
            _ => &[".sqlite3", ".sqlite", ".db", ".accdb", ".mdb", ".tsv", ".txt"],
        }
    }
    /// VBA と同じく、フォルダとファイル名をそのままつなぐ
    pub fn db_path(&self) -> String {
        format!("{}{}", self.db_folder, self.db_file)
    }
}

const FILTER_FIELDS: [&str; 3] = ["納入先名", "用途名", "包装仕様書№"];

pub fn load_coil() -> Result<CoilSettings, ConfigError> {
    let f = File::load("coilmaster.json")?;
    let source = f.one_of("data_source", "sqlite", &["sqlite", "access", "dump_file"],
        "data_source は sqlite / access / dump_file のいずれかを指定してください")?;
    let sq = f.section("sqlite")?;
    let busy = f.number(&sq, "busy_timeout_sec", 5.0)?;
    let wait = f.number(&sq, "retry_wait_sec", 1.0)?;
    let retries = match sq.get("retries") {
        None => 3,
        Some(v) => match v.as_i64() {
            Some(n) if (0..=20).contains(&n) => n,
            _ => return f.bad("sqlite.retries は 0～20 の整数で指定してください"),
        },
    };
    let fresh = match f.data.get("freshness_check_sec") {
        None => 60,
        Some(v) => match v.as_i64() {
            Some(n) if n >= 0 => n,
            _ => return f.bad("freshness_check_sec は 0 以上の整数で指定してください"),
        },
    };
    let cs = f.section("cscript")?;
    let strings = |v: &Value| v.as_array().and_then(|a| a.iter().map(|x| x.as_str().map(str::to_string)).collect::<Option<Vec<_>>>());
    let paths = match cs.get("paths") {
        None => vec!["%SystemRoot%\\System32\\cscript.exe".into(), "%SystemRoot%\\SysWOW64\\cscript.exe".into()],
        Some(v) => match strings(v) {
            Some(a) => a,
            None => return f.bad("cscript.paths は文字列の配列で指定してください"),
        },
    };
    let timeout = match cs.get("timeout_sec") {
        None => 120,
        Some(v) => match v.as_i64() {
            Some(n) if n > 0 => n,
            _ => return f.bad("cscript.timeout_sec は正の整数で指定してください"),
        },
    };
    let mode = f.one_of("lb1_index_mode", "selected_row", &["selected_row", "vba_raw_index"],
        "lb1_index_mode は selected_row または vba_raw_index を指定してください")?;
    let dump = PathBuf::from(f.text("dump_file", Some("data/sample/coil_master_sample.tsv"), false)?);
    let dump = if dump.is_absolute() { dump } else { app::root().join(dump) };
    Ok(CoilSettings {
        data_source: source,
        db_folder: f.text("db_folder", None, false)?,
        db_file: f.text("db_file", None, false)?,
        table_name: f.text("table_name", None, false)?,
        provider: f.text("provider", Some("Microsoft.ACE.OLEDB.12.0"), false)?,
        target_url: f.text("target_url", None, false)?,
        filter_nos: f.text("filter_nos", Some(""), true)?,
        dump_file: dump,
        cscript_paths: paths,
        cscript_timeout_sec: timeout,
        lb1_index_mode: mode,
        search_fields: match f.data.get("search_fields") {
            None => FILTER_FIELDS.iter().map(|s| s.to_string()).collect(),
            Some(v) => match strings(v) {
                Some(a) if !a.is_empty() && a.iter().all(|s| !s.is_empty()) => a,
                _ => return f.bad("search_fields は文字列の配列で指定してください"),
            },
        },
        data_cache_minutes: f.number(&f.data, "data_cache_minutes", 10.0)?,
        sqlite_busy_timeout_sec: busy,
        sqlite_retries: retries,
        sqlite_retry_wait_sec: wait,
        freshness_check_sec: fresh,
    })
}

// ---------------------------------------------------------------------- vba_compat.json / maintenance.json
#[derive(Clone, Debug)]
pub struct CompatSettings {
    pub text_engine: String,
    pub locale: String,
    pub instr_mode: String,
    pub strconv_mode: String,
    pub trim_chars: String,
    pub dict_mode: String,
}

pub fn load_compat() -> Result<CompatSettings, ConfigError> {
    let f = File::load("vba_compat.json")?;
    let s = CompatSettings {
        text_engine: f.text("text_engine", Some("auto"), false)?,
        locale: f.text("locale", Some(""), true)?,
        instr_mode: f.text("instr_mode", Some("window"), false)?,
        strconv_mode: f.text("strconv_mode", Some("ansi_roundtrip"), false)?,
        trim_chars: f.text("trim_chars", Some(" \u{3000}"), false)?,
        dict_mode: f.text("dict_mode", Some("text_compare"), false)?,
    };
    for (key, v, choices) in [
        ("dict_mode", &s.dict_mode, &["text_compare", "ignore_case"][..]),
        ("text_engine", &s.text_engine, &["auto", "windows", "fallback"][..]),
        ("instr_mode", &s.instr_mode, &["window", "nls_find"][..]),
        ("strconv_mode", &s.strconv_mode, &["ansi_roundtrip", "unicode"][..]),
    ] {
        if !choices.contains(&v.as_str()) {
            return f.bad(format!("{key} は {} を指定してください", choices.join(" / ")));
        }
    }
    Ok(s)
}

#[derive(Clone, Debug)]
pub struct MaintSettings {
    pub output_dir: String,
    pub preview_rows: i64,
    pub max_upload_mb: i64,
    pub duplicate_compare: String,
    pub duplicate_scope: String,
    pub narrow_mode: String,
    pub sessions_max: i64,
}

pub fn load_maint() -> Result<MaintSettings, ConfigError> {
    let f = File::load("maintenance.json")?;
    // 前の版は int() で切り捨てていた(3.7 → 3)
    let int = |key: &str, d: i64| match f.data.get(key) {
        None => Ok(d),
        Some(Value::Number(n)) => Ok(n.as_i64().unwrap_or_else(|| n.as_f64().unwrap_or(0.0) as i64)),
        Some(_) => f.bad(format!("{key} は整数で指定してください")),
    };
    let s = MaintSettings {
        output_dir: f.text("output_dir", Some(""), true)?,
        preview_rows: int("preview_rows", 200)?,
        max_upload_mb: int("max_upload_mb", 50)?,
        duplicate_compare: f.text("duplicate_compare", Some("ignore_case"), false)?,
        sessions_max: int("sessions_max", 5)?,
        duplicate_scope: f.text("duplicate_scope", Some("row"), false)?,
        narrow_mode: f.text("narrow_mode", Some("intent"), false)?,
    };
    if !["row", "excel_range"].contains(&s.duplicate_scope.as_str()) {
        return f.bad("duplicate_scope は row または excel_range を指定してください");
    }
    if !["intent", "vba"].contains(&s.narrow_mode.as_str()) {
        return f.bad("narrow_mode は intent または vba を指定してください");
    }
    if !["ignore_case", "exact"].contains(&s.duplicate_compare.as_str()) {
        return f.bad("duplicate_compare は ignore_case または exact を指定してください");
    }
    if s.preview_rows <= 0 || s.max_upload_mb <= 0 || s.sessions_max <= 0 {
        return f.bad("preview_rows / max_upload_mb / sessions_max は正の整数で指定してください");
    }
    Ok(s)
}
