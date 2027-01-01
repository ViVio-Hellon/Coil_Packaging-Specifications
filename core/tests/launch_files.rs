//! 入口のファイル(CP932・CRLF・exe を呼ぶだけ)と、版・残り物の確認
use std::path::{Path, PathBuf};

use coil_core::{app, cp932};

fn root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("..")
}
fn text(name: &str) -> String {
    let raw = std::fs::read(root().join(name)).unwrap();
    assert!(!String::from_utf8_lossy(&raw).replace("\r\n", "").contains('\n'), "{name} に LF だけの改行がある");
    cp932::decode(&raw).unwrap_or_else(|e| panic!("{name}: {e}"))
}

#[test]
fn entries_only_call_the_exe() {
    for (name, call) in [("launcher_check.bat", "--status --text"), ("launcher_stop.bat", "--stop %*"), ("stop.bat", "--stop %*")] {
        let t = text(name);
        assert!(t.contains(&format!("start \"\" /b /wait \"%EXE%\" {call}")) && t.contains("exit /b %errorlevel%"), "{name}");
        assert!(!t.lines().any(|l| l.trim_start().starts_with("pause")), "{name}");
    }
    for name in ["Start.vbs", "start.bat"] {
        assert!(text(name).contains("--browser"), "{name}");
    }
    for name in ["Start.vbs", "start.bat", "stop.bat", "launcher_check.bat", "launcher_stop.bat"] {
        let t = text(name);
        assert!(app::EXE_NAMES.iter().all(|e| t.contains(e)), "{name}");
        assert!(!t.to_lowercase().contains("python"), "{name}");
        if name.ends_with(".bat") {
            assert!(t.split("chcp 932").next().unwrap().is_ascii(), "{name}");
        }
    }
    assert!(text("tools/vba/modMigrationVerify.bas").starts_with("Attribute VB_Name = \"modMigrationVerify\""));
}

/// 版を書いてよいのは src-tauri/Cargo.toml だけ
#[test]
fn the_version_is_written_once() {
    let read = |p: &str| std::fs::read_to_string(root().join(p)).unwrap();
    assert!(read("src-tauri/Cargo.toml").contains(&format!("\nversion = \"{}\"", app::VERSION)));
    for p in ["src-tauri/tauri.conf.json", "config/app_config.json"] {
        let v: serde_json::Value = serde_json::from_str(&read(p)).unwrap();
        assert!(v.get("version").is_none(), "{p}");
    }
}

#[test]
fn nothing_left_of_the_previous_language() {
    fn walk(p: &Path, out: &mut Vec<PathBuf>) {
        for e in std::fs::read_dir(p).unwrap().flatten() {
            let n = e.file_name().to_string_lossy().into_owned();
            if e.path().is_dir() {
                if !["target", ".git", "node_modules", "dist", "previous"].contains(&n.as_str()) { walk(&e.path(), out) }
            } else if n.ends_with(".py") || n.ends_with(".pyw") || n == "requirements.txt" {
                out.push(e.path());
            }
        }
    }
    let mut left = Vec::new();
    walk(&root(), &mut left);
    assert!(left.is_empty(), "{left:?}");
}
