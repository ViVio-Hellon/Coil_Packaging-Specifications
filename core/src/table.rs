//! 包装仕様マスタの読込(共通の形・一時保存・変更の検知)
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, UNIX_EPOCH};

use crate::app::{self, Paths};
use crate::config::CoilSettings;
use crate::logout::Log;
use crate::{access, sqlite};

pub type Cell = Option<String>;
/// ファイルの状態(更新時刻・大きさ・SQLite の変更カウンター・-wal の更新時刻と大きさ)
pub type Signature = (u128, u64, i64, u128, u64);

#[derive(Debug, Clone, Default)]
pub struct Table {
    pub fields: Vec<String>,
    pub types: Vec<i64>,
    pub rows: Vec<Vec<Cell>>,
    pub count: i64,
    pub source: String,
    pub loaded_at: String,
    pub read_ms: u64,
    pub warnings: Vec<String>,
    pub signature: Option<Signature>,
    pub journal_mode: String,
}

/// 読込の失敗(段階・番号・説明・出どころ)。番号 -1 は VBA の番号が無いもの
#[derive(Debug, Clone, PartialEq)]
pub struct ReadError {
    pub stage: String,
    pub number: i64,
    pub description: String,
    pub source: String,
}
impl ReadError {
    pub fn new(stage: &str, number: i64, description: impl Into<String>, source: &str) -> ReadError {
        ReadError { stage: stage.into(), number, description: description.into(), source: source.into() }
    }
    /// 「（Err=番号）」。番号が無ければ空
    pub fn suffix(&self) -> String {
        if self.number == -1 { String::new() } else { format!("（Err={}）", self.number) }
    }
}

/// 共有フォルダが答えないときに待ち続けない。時間内に終わらなければ None
pub fn with_timeout<T: Send + 'static>(limit: Duration, f: impl FnOnce() -> T + Send + 'static) -> Option<T> {
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let _ = tx.send(f());
    });
    rx.recv_timeout(limit).ok()
}
pub const PROBE: Duration = Duration::from_secs(3);

pub fn file_signature(path: &str) -> Option<Signature> {
    let stat = |p: &str| {
        let m = std::fs::metadata(p).ok()?;
        Some((m.modified().ok()?.duration_since(UNIX_EPOCH).unwrap_or_default().as_nanos(), m.len()))
    };
    let (time, size) = stat(path)?;
    let mut head = [0u8; 28];
    let counter = match std::fs::File::open(path).and_then(|mut f| std::io::Read::read_exact(&mut f, &mut head)) {
        Ok(()) if head.starts_with(b"SQLite format 3\0") => u32::from_be_bytes([head[24], head[25], head[26], head[27]]) as i64,
        _ => -1,
    };
    let (wt, ws) = stat(&format!("{path}-wal")).unwrap_or((0, 0));
    Some((time, size, counter, wt, ws))
}

/// 読込元。どれも読むだけで、元のファイルを変えない
pub enum Source {
    Sqlite(sqlite::Reader),
    Access(access::Reader),
    DumpFile(std::path::PathBuf),
}

impl Source {
    pub fn from_settings(s: &CoilSettings, paths: &Paths, log: &Log) -> Source {
        match s.data_source.as_str() {
            "dump_file" => {
                log.warn(format!("data_source=dump_file（開発・デモ用データ）: {}", s.dump_file.display()));
                Source::DumpFile(s.dump_file.clone())
            }
            "access" => Source::Access(access::Reader::new(s, paths, log.clone())),
            _ => Source::Sqlite(sqlite::Reader::new(s, log.clone())),
        }
    }
    pub fn signature(&self, db_path: &str) -> Option<Signature> {
        let p = match self {
            Source::DumpFile(p) => p.display().to_string(),
            _ => db_path.to_string(),
        };
        with_timeout(PROBE, move || file_signature(&p)).flatten()
    }
    pub fn read(&self, db_path: &str, table: &str) -> Result<Table, ReadError> {
        match self {
            Source::Sqlite(r) => r.read(db_path, table),
            Source::Access(r) => r.read(db_path, table),
            Source::DumpFile(p) => read_dump_file(p),
        }
    }
}

fn read_dump_file(p: &Path) -> Result<Table, ReadError> {
    let raw = std::fs::read(p).map_err(|_| ReadError::new("CONNECT", -2147467259, format!("ファイルが見つかりません: {}", p.display()), "DumpFileReader"))?;
    let started = Instant::now();
    let mut t = access::parse_dump(&access::decode_dump(&raw), &p.display().to_string())?;
    t.read_ms = started.elapsed().as_millis() as u64;
    Ok(t)
}

struct Cached {
    key: (String, String),
    table: Arc<Table>,
    at: Instant,
    day: String,
}

/// 直近に読んだ表を使い回す。DB が変わった・日付が変わった・［最新に更新］のときは読み直す
pub struct Reader {
    source: Source,
    keep: Duration,
    log: Log,
    cached: Mutex<Option<Cached>>,
    /// 直前の read が一時保存を使ったか(記録用)
    pub last_hit: AtomicBool,
}

impl Reader {
    pub fn new(source: Source, minutes: f64, log: Log) -> Reader {
        Reader { source, keep: Duration::from_secs_f64(minutes * 60.0), log, cached: Mutex::new(None), last_hit: AtomicBool::new(false) }
    }

    /// 読んだときから DB が変わったか。分からなければ None
    pub fn is_changed(&self, db_path: &str, signature: Option<Signature>) -> Option<bool> {
        let before = signature?;
        Some(self.source.signature(db_path)? != before)
    }

    pub fn read(&self, db_path: &str, table: &str, force: bool) -> Result<Arc<Table>, ReadError> {
        let key = (db_path.to_string(), table.to_string());
        let hit = {
            let c = self.cached.lock().unwrap_or_else(|e| e.into_inner());
            c.as_ref().filter(|c| c.key == key && !force && c.at.elapsed() < self.keep).map(|c| (c.table.clone(), c.day.clone()))
        };
        if let Some((t, day)) = hit {
            let why = if day != app::stamp("%Y/%m/%d") {
                "日付が変わったため"
            } else if self.is_changed(db_path, t.signature) == Some(true) {
                "他の PC でマスタが更新されたため"
            } else {
                self.log.info(format!("[LoadFromAccdb] 一時保存のデータを使用（{} 読込分）", t.loaded_at));
                self.last_hit.store(true, Ordering::SeqCst);
                return Ok(t);
            };
            self.log.info(format!("[LoadFromAccdb] {why}読み直します"));
        }
        self.last_hit.store(false, Ordering::SeqCst);
        let sig = self.source.signature(db_path); // 読む前に取る(読んでいる間に書かれても次に気付ける)
        let mut data = self.source.read(db_path, table)?;
        data.signature = sig;
        data.loaded_at = app::stamp(app::DATETIME);
        let data = Arc::new(data);
        *self.cached.lock().unwrap_or_else(|e| e.into_inner()) =
            Some(Cached { key, table: data.clone(), at: Instant::now(), day: app::stamp("%Y/%m/%d") });
        Ok(data)
    }
}
