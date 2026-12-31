//! 設定ファイルの更新(マスタ整備の画面から)。
//! 変える項目だけを最新の内容に重ね、前の内容を backup\ に残してから置き換える。
use std::io::Write;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant, SystemTime};

use serde_json::{Map, Value};
use sha1::{Digest, Sha1};

use crate::app;
use crate::config::strip_bom;

#[derive(Debug)]
pub enum SaveError {
    /// 画面に出したあと、他の人が同じ項目を先に変えていた
    Conflict(Vec<String>),
    /// 他の PC が保存している最中
    Busy,
    Failed(String),
}

/// 設定ファイルの版(内容のハッシュ)。読めなければ空
pub fn revision(name: &str) -> String {
    match std::fs::read(app::config_dir().join(name)) {
        Ok(raw) => Sha1::digest(&raw).iter().take(8).map(|b| format!("{b:02x}")).collect(),
        Err(_) => String::new(),
    }
}

/// 保存を 1 人ずつにする錠(共有フォルダでも効くように、ファイルを排他で作る方式)
struct Lock(PathBuf);
impl Lock {
    fn take(path: &Path) -> Result<Lock, SaveError> {
        let lock = PathBuf::from(format!("{}.lock", path.display()));
        let end = Instant::now() + Duration::from_secs(5);
        loop {
            match std::fs::OpenOptions::new().write(true).create_new(true).open(&lock) {
                Ok(mut f) => {
                    let _ = write!(f, "{} {}", std::process::id(), app::stamp(app::DATETIME));
                    return Ok(Lock(lock));
                }
                Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {
                    // 30 秒より古いものは異常終了の残り
                    let old = std::fs::metadata(&lock).and_then(|m| m.modified())
                        .map(|t| SystemTime::now().duration_since(t).unwrap_or_default() > Duration::from_secs(30)).unwrap_or(false);
                    if old && std::fs::remove_file(&lock).is_ok() {
                        continue;
                    }
                    if Instant::now() > end {
                        return Err(SaveError::Busy);
                    }
                    std::thread::sleep(Duration::from_millis(200));
                }
                Err(e) => return Err(SaveError::Failed(e.to_string())),
            }
        }
    }
}
impl Drop for Lock {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.0);
    }
}

/// Python の == と同じ比べ方(1 と 1.0 は同じ)
fn same(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Number(x), Value::Number(y)) => x == y || x.as_f64() == y.as_f64(),
        _ => a == b,
    }
}

pub fn update_json(path: &Path, changes: &Map<String, Value>, backup_dir: &Path, expected: Option<&Map<String, Value>>) -> Result<PathBuf, SaveError> {
    let io = |e: std::io::Error| SaveError::Failed(e.to_string());
    let _lock = Lock::take(path)?;
    let raw = std::fs::read(path).map_err(io)?;
    let mut data: Map<String, Value> = serde_json::from_slice(strip_bom(&raw)).map_err(|e| SaveError::Failed(e.to_string()))?;
    if let Some(ex) = expected {
        let diff: Vec<String> = ex.iter().filter(|(k, v)| !same(data.get(*k).unwrap_or(&Value::Null), v)).map(|(k, _)| k.clone()).collect();
        if !diff.is_empty() {
            return Err(SaveError::Conflict(diff));
        }
    }
    std::fs::create_dir_all(backup_dir).map_err(io)?;
    let stem = path.file_stem().unwrap_or_default().to_string_lossy();
    let ext = path.extension().map(|e| format!(".{}", e.to_string_lossy())).unwrap_or_default();
    let backup = backup_dir.join(format!("{stem}_{}{ext}", app::stamp("%Y%m%d_%H%M%S")));
    std::fs::write(&backup, &raw).map_err(io)?;
    for (k, v) in changes {
        data.insert(k.clone(), v.clone());
    }
    let tmp = PathBuf::from(format!("{}.tmp{}", path.display(), std::process::id()));
    let text = serde_json::to_string_pretty(&Value::Object(data)).map_err(|e| SaveError::Failed(e.to_string()))?;
    std::fs::write(&tmp, text + "\n").map_err(io)?;
    std::fs::rename(&tmp, path).map_err(io)?;
    Ok(backup)
}
