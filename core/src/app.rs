//! このツールの名前と置き場所
use std::path::{Path, PathBuf};

pub const APP_ID: &str = "CoilPackagingSpec";
pub const DISPLAY_NAME: &str = "コイル包装仕様表示";
/// 版。src-tauri/Cargo.toml の version だけで決める(build.rs が読む)
pub const VERSION: &str = env!("COIL_VERSION");
pub const HOST: &str = "127.0.0.1";
/// 同じフォルダに置く exe の名前
pub const EXE_NAMES: [&str; 2] = ["コイル包装仕様表示.exe", "CoilPackagingSpec.exe"];

/// exe のあるフォルダ(config\ をここから読む。前の版と同じ並び)
pub fn root() -> PathBuf {
    std::env::current_exe().ok().and_then(|p| p.parent().map(Path::to_path_buf)).unwrap_or_else(|| PathBuf::from("."))
}

fn env_path(name: &str) -> Option<PathBuf> {
    std::env::var_os(name).filter(|v| !v.is_empty()).map(PathBuf::from)
}

pub fn config_dir() -> PathBuf {
    env_path("APP_CONFIG_DIR").unwrap_or_else(|| root().join("config"))
}

/// 端末ごとの置き場所(%LOCALAPPDATA%\CoilPackagingSpec。前の版と同じ)
pub fn local_base() -> PathBuf {
    if let Some(p) = env_path("APP_LOCAL_BASE") {
        return p;
    }
    if let Some(p) = env_path("LOCALAPPDATA") {
        return p.join(APP_ID);
    }
    env_path("HOME").unwrap_or_else(|| PathBuf::from(".")).join(".local").join("share").join(APP_ID)
}

#[derive(Clone, Debug)]
pub struct Paths {
    pub base: PathBuf,
    pub runtime: PathBuf,
    pub logs: PathBuf,
    pub work: PathBuf,
    pub backup: PathBuf,
}

impl Paths {
    pub fn at(base: PathBuf) -> Paths {
        Paths { runtime: base.join("runtime"), logs: base.join("logs"), work: base.join("work"), backup: base.join("backup"), base }
    }
    pub fn current() -> Paths {
        Paths::at(local_base())
    }
    pub fn ensure(self) -> Paths {
        for p in [&self.runtime, &self.logs, &self.work, &self.backup] {
            let _ = std::fs::create_dir_all(p);
        }
        self
    }
    pub fn output_dir(&self) -> PathBuf {
        self.work.join("output")
    }
}

/// 32 桁の 16 進(画面・取込の番号)
pub fn hex_id() -> String {
    let mut b = [0u8; 16];
    let _ = getrandom::getrandom(&mut b);
    b.iter().map(|x| format!("{x:02x}")).collect()
}

pub fn stamp(fmt: &str) -> String {
    chrono::Local::now().format(fmt).to_string()
}
pub const DATETIME: &str = "%Y/%m/%d %H:%M:%S";
