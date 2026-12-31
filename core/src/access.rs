//! Access(.accdb)の読込: exe ─ cscript.exe ─ VBScript ─ ADODB ─ ACE OLE DB ─ Access
//!
//! VBScript は exe に埋め込み、使うときに work\ へ書き出す(前の版と同じ中身)。
use std::path::PathBuf;
use std::time::{Duration, Instant};

use crate::app::{self, Paths};
use crate::config::CoilSettings;
use crate::logout::Log;
use crate::table::{ReadError, Table};
use crate::os;

/// Shift_JIS のまま埋め込む
pub const SCRIPT: &[u8] = include_bytes!("read_access_table.vbs");
const MAGIC: &str = "#COILMASTER-DUMP";
/// ADO「プロバイダーが見つかりません」
const NO_PROVIDER: [i64; 2] = [3706, -2146824582];

fn unescape(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut it = s.chars().peekable();
    while let Some(c) = it.next() {
        if c != '\\' || it.peek().is_none() {
            out.push(c);
            continue;
        }
        match it.next().unwrap() {
            '\\' => out.push('\\'),
            't' => out.push('\t'),
            'r' => out.push('\r'),
            'n' => out.push('\n'),
            '0' => out.push('\0'),
            x => {
                out.push('\\');
                out.push(x);
            }
        }
    }
    out
}

pub fn decode_dump(raw: &[u8]) -> String {
    if let Some(rest) = raw.strip_prefix(b"\xff\xfe") {
        let u: Vec<u16> = rest.chunks_exact(2).map(|b| u16::from_le_bytes([b[0], b[1]])).collect();
        return String::from_utf16_lossy(&u);
    }
    String::from_utf8_lossy(raw).into_owned()
}

pub fn parse_dump(text: &str, source: &str) -> Result<Table, ReadError> {
    let bad = |m: String| Err(ReadError::new("PARSE", -1, m, source));
    let text = text.strip_prefix('\u{feff}').unwrap_or(text);
    let mut lines = text.split('\n');
    if !lines.next().unwrap_or("").starts_with(MAGIC) {
        return bad("読込結果の形式が正しくありません".into());
    }
    let mut fields: Option<Vec<String>> = None;
    let mut t = Table { count: -1, source: source.into(), ..Default::default() };
    let mut ended = false;
    for line in lines {
        let line = line.strip_suffix('\r').unwrap_or(line);
        let parts: Vec<&str> = line.split('\t').collect();
        if line.starts_with("#ERROR\t") {
            let p = |i: usize| parts.get(i).copied().unwrap_or("");
            return Err(ReadError { stage: p(1).into(), number: p(2).trim().parse().unwrap_or(-1), description: unescape(p(3)), source: unescape(p(4)) });
        }
        if line.starts_with("#FIELDS") {
            fields = Some(parts[1..].iter().map(|x| unescape(x)).collect());
        } else if line.starts_with("#TYPES") {
            t.types = parts[1..].iter().filter_map(|x| x.trim().parse().ok()).collect();
        } else if line.starts_with("#COUNT") {
            t.count = parts.get(1).and_then(|x| x.trim().parse().ok()).unwrap_or(-1);
        } else if line == "#END" {
            ended = true;
            break;
        } else if parts[0] == "R" {
            let Some(f) = &fields else { return bad("フィールド行より前にデータ行があります".into()) };
            if parts.len() - 1 != f.len() {
                return bad(format!("列数が一致しません（{} 行目）", t.rows.len() + 1));
            }
            let mut row = Vec::with_capacity(f.len());
            for (tok, name) in parts[1..].iter().zip(f) {
                row.push(match *tok {
                    "\\N" | "\\E" => None,
                    x if x.starts_with("\\X") => {
                        let w = format!("文字列化できない値: フィールド[{name}] 型={}", unescape(&x[2..]));
                        if !t.warnings.contains(&w) {
                            t.warnings.push(w);
                        }
                        Some(String::new())
                    }
                    x => Some(unescape(x)),
                });
            }
            t.rows.push(row);
        }
    }
    if !ended {
        return Err(ReadError::new("READ", -1, "読込結果が途中で終わっています（処理が中断された可能性）", source));
    }
    let Some(f) = fields else { return bad("フィールド情報がありません".into()) };
    t.fields = f;
    if t.count >= 0 && t.count != t.rows.len() as i64 {
        t.warnings.push(format!("RecordCount({}) と読込件数({}) が一致しません", t.count, t.rows.len()));
    }
    Ok(t)
}

pub struct Reader {
    work: PathBuf,
    cscript: Vec<String>,
    timeout: i64,
    provider: String,
    log: Log,
}

impl Reader {
    pub fn new(s: &CoilSettings, paths: &Paths, log: Log) -> Reader {
        Reader { work: paths.work.clone(), cscript: s.cscript_paths.clone(), timeout: s.cscript_timeout_sec, provider: s.provider.clone(), log }
    }

    pub fn read(&self, db_path: &str, table: &str) -> Result<Table, ReadError> {
        let fail = |m: &str| Err(ReadError::new("CSCRIPT", -1, m, ""));
        if !cfg!(windows) {
            return fail("Access 読込は Windows（cscript.exe）でのみ実行できます");
        }
        let mut exes: Vec<String> = Vec::new();
        for p in &self.cscript {
            let p = os::expand_env(p);
            if std::path::Path::new(&p).is_file() && !exes.contains(&p) {
                exes.push(p);
            }
        }
        if exes.is_empty() {
            return fail("cscript.exe が見つかりません（設定 cscript.paths を確認）");
        }
        let mut last = None;
        for exe in &exes {
            match self.run(exe, db_path, table) {
                Err(e) if NO_PROVIDER.contains(&e.number) || e.description.to_lowercase().contains("provider") || e.description.contains("プロバイダー") => {
                    self.log.info(format!("[Access] {exe} でプロバイダー未登録。別のビット数の cscript で再試行します"));
                    last = Some(e);
                }
                other => return other,
            }
        }
        Err(last.unwrap())
    }

    fn run(&self, exe: &str, db_path: &str, table: &str) -> Result<Table, ReadError> {
        let fail = |code: i64, m: String| ReadError::new("CSCRIPT", code, m, exe);
        let io = |e: std::io::Error| fail(-1, format!("cscript を動かせません: {e}"));
        std::fs::create_dir_all(&self.work).map_err(io)?;
        let id = app::hex_id();
        let script = Temp(self.work.join(format!("read_access_table_{id}.vbs")));
        let out = Temp(self.work.join(format!("access_dump_{id}.txt")));
        std::fs::write(&script.0, SCRIPT).map_err(io)?;
        let started = Instant::now();
        let mut child = os::hidden_command(exe)
            .args(["//nologo", "//B", &format!("//T:{}", self.timeout)])
            .arg(&script.0).args([db_path, table]).arg(&out.0).arg(&self.provider)
            .stdin(std::process::Stdio::null()).stdout(std::process::Stdio::null()).stderr(std::process::Stdio::null())
            .spawn().map_err(io)?;
        let limit = Duration::from_secs(self.timeout as u64 + 15);
        let code = loop {
            if let Some(st) = child.try_wait().map_err(io)? {
                break st.code().unwrap_or(-1);
            }
            if started.elapsed() > limit {
                let _ = child.kill();
                let _ = child.wait();
                return Err(fail(-1, format!("Access 読込がタイムアウトしました（{} 秒）", self.timeout)));
            }
            std::thread::sleep(Duration::from_millis(20));
        };
        let ms = started.elapsed().as_millis() as u64;
        self.log.info(format!("[Access] cscript={exe} 終了コード={code} 所要={ms}ms"));
        let raw = std::fs::read(&out.0).map_err(|_| fail(code as i64, format!("VBScript が結果を出力しませんでした（終了コード {code}）")))?;
        let mut t = parse_dump(&decode_dump(&raw), db_path)?;
        t.read_ms = ms;
        Ok(t)
    }
}

/// 使い終わったら消す一時ファイル
struct Temp(PathBuf);
impl Drop for Temp {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.0);
    }
}
