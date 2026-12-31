//! SQLite(.sqlite3)の読込。共有フォルダの、ほかのツールが書き込むファイルなので、
//! 読み取り専用で開き、1 回の読込を 1 つのトランザクションにして、読み終えたらすぐ閉じる。
use std::sync::OnceLock;
use std::time::{Duration, Instant};

use regex::Regex;
use rusqlite::types::ValueRef;
use rusqlite::{Connection, OpenFlags};

use crate::config::CoilSettings;
use crate::logout::Log;
use crate::pyjson::float_repr;
use crate::table::{with_timeout, ReadError, Table, PROBE};

pub struct Reader {
    timeout: Duration,
    retries: i64,
    wait: Duration,
    log: Log,
}

struct Raw {
    names: Vec<String>,
    is_date: Vec<bool>,
    rows: Vec<Vec<Option<String>>>,
    bad: Vec<bool>,
    journal: String,
}

/// 読み取り専用で開く(無いファイルを作らない・書き込めない)
pub fn open(path: &str, timeout: Duration) -> rusqlite::Result<Connection> {
    let con = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX)?;
    con.busy_timeout(timeout)?;
    con.execute_batch("PRAGMA query_only = ON")?;
    Ok(con)
}

fn quote(name: &str) -> String {
    format!("\"{}\"", name.replace('"', "\"\""))
}

/// 値を VBA の CStr に近い文字にする。Err = 文字にできない(バイナリ)
pub fn to_text(v: ValueRef<'_>, is_date: bool) -> Result<Option<String>, ()> {
    Ok(Some(match v {
        ValueRef::Null => return Ok(None),
        ValueRef::Integer(i) => i.to_string(),
        ValueRef::Real(f) if f.fract() == 0.0 && f.abs() < 1e15 => (f as i64).to_string(),
        ValueRef::Real(f) => float_repr(f),
        ValueRef::Blob(_) => return Err(()),
        ValueRef::Text(t) => {
            let s = String::from_utf8_lossy(t).into_owned();
            if is_date { access_date(&s).unwrap_or(s) } else { s }
        }
    }))
}

/// 2024-01-05 09:07:03 → 2024/01/05 9:07:03(Access と同じ書き方)
fn access_date(s: &str) -> Option<String> {
    static RE: OnceLock<Regex> = OnceLock::new();
    let re = RE.get_or_init(|| Regex::new(r"^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?)?\n?$").unwrap());
    let m = re.captures(s)?;
    let g = |i: usize| m.get(i).map(|x| x.as_str());
    let mut out = format!("{}/{}/{}", &m[1], &m[2], &m[3]);
    if let (Some(h), Some(mi)) = (g(4), g(5)) {
        let sec = g(6).unwrap_or("00");
        if (h, mi, sec) != ("00", "00", "00") {
            out.push_str(&format!(" {}:{mi}:{sec}", h.parse::<u32>().unwrap_or(0)));
        }
    }
    Some(out)
}

fn is_busy(msg: &str) -> bool {
    let m = msg.to_lowercase();
    m.contains("locked") || m.contains("busy")
}

/// SQLite の短い説明文(rusqlite が付ける詳しい説明ではなく、エラーの文だけ)
fn text_of(e: &rusqlite::Error) -> String {
    match e {
        rusqlite::Error::SqliteFailure(_, Some(m)) if m.starts_with("unable to open") => m.split(": ").next().unwrap_or(m).to_string(),
        rusqlite::Error::SqliteFailure(_, Some(m)) => m.clone(),
        other => other.to_string(),
    }
}

impl Reader {
    pub fn new(s: &CoilSettings, log: Log) -> Reader {
        Reader {
            timeout: Duration::from_secs_f64(s.sqlite_busy_timeout_sec), retries: s.sqlite_retries,
            wait: Duration::from_secs_f64(s.sqlite_retry_wait_sec), log,
        }
    }

    pub fn read(&self, db_path: &str, table: &str) -> Result<Table, ReadError> {
        let p = db_path.to_string();
        match with_timeout(PROBE, move || std::path::Path::new(&p).is_file()) {
            None => return Err(ReadError::new("CONNECT", -1, "フォルダーが応答しません（ネットワーク・共有フォルダーを確認してください）", "sqlite")),
            Some(false) => return Err(ReadError::new("CONNECT", -1, "ファイルが見つかりません（またはフォルダーにアクセスできません）", "sqlite")),
            Some(true) => {}
        }
        let started = Instant::now();
        let mut attempt = 0;
        let raw = loop {
            match self.read_once(db_path, table) {
                Ok(r) => break r,
                Err(msg) if is_busy(&msg) && attempt < self.retries => {
                    attempt += 1;
                    let wait = self.wait * attempt as u32;
                    self.log.info(format!("[SQLite] 他の PC が書き込み中のため {:.1} 秒後に読み直します（{attempt}/{}）: {msg}", wait.as_secs_f64(), self.retries));
                    std::thread::sleep(wait);
                }
                Err(msg) => return Err(self.explain(&msg, table, db_path)),
            }
        };
        let mut bad: Vec<&String> = raw.names.iter().zip(&raw.bad).filter(|(_, b)| **b).map(|(n, _)| n).collect();
        bad.sort();
        let mut warnings: Vec<String> = bad.iter().map(|n| format!("文字列化できない値: フィールド[{n}]（バイナリ）")).collect();
        if raw.journal == "wal" {
            warnings.push("データベースが WAL モードです。共有フォルダーでは他の PC から正しく読めないことがあります（DELETE モードを推奨）".into());
        }
        let ms = started.elapsed().as_millis() as u64;
        self.log.info(format!("[SQLite] 読込 {} 件 / {} 項目 / {ms} ms（journal_mode={}）", raw.rows.len(), raw.names.len(), raw.journal));
        Ok(Table {
            types: vec![0; raw.names.len()], count: raw.rows.len() as i64, fields: raw.names, rows: raw.rows,
            source: db_path.into(), read_ms: ms, warnings, journal_mode: raw.journal, ..Default::default()
        })
    }

    fn read_once(&self, path: &str, table: &str) -> Result<Raw, String> {
        let err = |e: rusqlite::Error| text_of(&e);
        let con = open(path, self.timeout).map_err(err)?;
        let journal = con.query_row("PRAGMA journal_mode", [], |r| r.get::<_, String>(0)).map_err(err)?.to_lowercase();
        con.execute_batch("BEGIN").map_err(err)?; // 項目と全行を同じ時点の内容で読む
        let mut date_types = std::collections::HashMap::new();
        {
            let mut st = con.prepare(&format!("PRAGMA table_info({})", quote(table))).map_err(err)?;
            let mut rows = st.query([]).map_err(err)?;
            while let Some(r) = rows.next().map_err(err)? {
                let t = r.get::<_, Option<String>>(2).map_err(err)?.unwrap_or_default().to_uppercase();
                date_types.insert(r.get::<_, String>(1).map_err(err)?, t.contains("DATE") || t.contains("TIME"));
            }
        }
        if date_types.is_empty() {
            return Err(format!("no such table: {table}"));
        }
        let ordered = format!("SELECT * FROM {} ORDER BY rowid", quote(table));
        let mut st = match con.prepare(&ordered) {
            Err(e) if e.to_string().to_lowercase().contains("rowid") => con.prepare(&format!("SELECT * FROM {}", quote(table))),
            other => other,
        }.map_err(err)?;
        let names: Vec<String> = st.column_names().iter().map(|s| s.to_string()).collect();
        let is_date: Vec<bool> = names.iter()
            .map(|n| ["日付", "日時", "年月日"].iter().any(|k| n.ends_with(k)) || date_types.get(n).copied().unwrap_or(false)).collect();
        let mut raw = Raw { bad: vec![false; names.len()], names, is_date, rows: Vec::new(), journal };
        let mut rows = st.query([]).map_err(err)?;
        while let Some(r) = rows.next().map_err(err)? {
            let mut row = Vec::with_capacity(raw.names.len());
            for i in 0..raw.names.len() {
                let v = r.get_ref(i).map_err(err)?;
                if let ValueRef::Text(t) = v {
                    if std::str::from_utf8(t).is_err() {
                        return Err(format!("Could not decode to UTF-8 column '{}' with text '{}'", raw.names[i], String::from_utf8_lossy(t)));
                    }
                }
                row.push(to_text(v, raw.is_date[i]).unwrap_or_else(|()| {
                    raw.bad[i] = true;
                    Some(String::new())
                }));
            }
            raw.rows.push(row);
        }
        drop(rows);
        drop(st);
        let _ = con.execute_batch("COMMIT");
        Ok(raw)
    }

    pub fn explain(&self, msg: &str, table: &str, db_path: &str) -> ReadError {
        let low = msg.to_lowercase();
        let make = |stage: &str, text: String| ReadError::new(stage, -1, text, "sqlite");
        if low.contains("readonly") && std::path::Path::new(&format!("{db_path}-journal")).exists() {
            let name = db_path.rsplit(['/', '\\']).next().unwrap_or(db_path);
            return make("OPEN", format!("書き込み途中で止まった跡（{name}-journal）があるため読めません。書き込み側のツールで一度データベースを開くと元に戻ります"));
        }
        if low.contains("no such table") {
            return make("OPEN", format!("テーブル「{table}」がありません"));
        }
        if is_busy(msg) {
            return make("READ", format!("他の PC が書き込み中のため読めませんでした（{} 回やり直しました）。少し待ってから［最新に更新］を押してください", self.retries));
        }
        if low.contains("not a database") || low.contains("malformed") {
            return make("OPEN", format!("SQLite のデータベースとして読めません（ファイルの破損・形式違いの可能性）: {msg}"));
        }
        if low.contains("unable to open") || low.contains("readonly") {
            return make("CONNECT", format!("ファイルを開けません（場所・アクセス権を確認してください）: {msg}"));
        }
        make("READ", msg.into())
    }
}
