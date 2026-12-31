//! 起動の準備と、診断(start.bat)
use std::sync::Arc;
use std::time::Duration;

use crate::app::{self, Paths};
use crate::config::CoilSettings;
use crate::control;
use crate::logout::{Log, Output};
use crate::services::{Configs, Services};
use crate::sqlite;
use crate::table::{file_signature, Source};
use crate::vba::Engine;

/// 設定を読み、ログと業務の処理を用意する。Err は利用者に見せる文(契約の config_error)
pub fn prepare(mode: &'static str, console: bool) -> Result<Arc<Services>, String> {
    let c = Configs::load().map_err(|e| format!("設定エラー: {e}"))?;
    let paths = Paths::current().ensure();
    let out = Output::from_config(&c.app, &paths.logs);
    out.set_console(console);
    let boot = out.logger("launcher");
    boot.info(format!("=== 起動 pid={} mode={mode} version={} アプリ配置={} ローカル={}", std::process::id(), app::VERSION, app::root().display(), paths.base.display()));
    let svc = Services::new(c, mode, paths, out.clone())?;
    let st = out.status();
    let s = |k: &str| st[k].as_str().unwrap_or("").to_string();
    let place = if s("using") == "shared" { "出力パス" } else { "この端末のローカル" };
    let note = if s("last_error").is_empty() { String::new() } else { format!(" ※ {}", s("last_error")) };
    svc.serverlog.info(format!("ログの出力先: {}（{place}）{note}", s("current_dir")));
    out.start_cleanup();
    Ok(svc)
}

/// 準備ができた(記録と見回り)
pub fn started(svc: &Arc<Services>, url: &str) {
    svc.start_watch();
    svc.serverlog.info(format!("起動完了 {}{url}", if svc.mode == "browser" { "ブラウザ版 " } else { "デスクトップ版" }));
    svc.record("サーバー起動", true, "", serde_json::json!({"mode": svc.mode, "url": url, "app_root": app::root().display().to_string(), "log_dir": svc.out.status()["current_dir"]}));
}

/// 終わるときの片付け(何度呼んでもよい)
pub fn finish(svc: &Services, why: &str) {
    control::finish();
    svc.serverlog.info(format!("=== 終了 理由={why}"));
    svc.record("サーバー終了", true, "", serde_json::json!({"reason": why}));
    svc.out.close();
}

/// 診断の表示。問題があれば false
pub fn diagnose() -> bool {
    let p = |t: String| control::out_line(&t);
    p("=".repeat(60));
    p(format!("{} {} 診断", app::DISPLAY_NAME, app::VERSION));
    p("=".repeat(60));
    p(format!("アプリ配置  : {}", app::root().display()));
    p(format!("設定        : {}", app::config_dir().display()));
    p(format!("ローカル領域: {}", app::local_base().display()));
    let c = match Configs::load() {
        Ok(c) => c,
        Err(e) => {
            p(format!("設定        : NG  {e}"));
            return false;
        }
    };
    let paths = Paths::current().ensure();
    let out = Output::from_config(&c.app, &paths.logs);
    let st = out.status();
    p(format!("ログ        : {}（{}）", st["current_dir"].as_str().unwrap_or(""), if st["using"] == "shared" { "出力パス" } else { "この端末のローカル" }));
    if c.app.log_output_dir.is_empty() {
        p("  ※ ログの出力パスが未設定です（config\\app_config.json の logging.output_dir）".into());
    } else if st["using"] != "shared" {
        p(format!("  ※ ログの出力パス {} に書けないため、ローカルに書きます（{}）", c.app.log_output_dir, st["last_error"].as_str().unwrap_or("")));
    }
    let mut ok = true;
    match Engine::new(&c.compat) {
        Ok(e) => {
            p(format!("文字列比較  : {}", e.describe()));
            if !e.is_native() {
                p("  ※ Windows NLS API が使えないため近似動作です（VBA と並び順等が一致しない可能性）".into());
                ok = !cfg!(windows);
            }
        }
        Err(e) => {
            p(format!("文字列比較  : NG  {e}"));
            ok = false;
        }
    }
    check_data(&c.coil, &paths) && ok
}

fn check_data(s: &CoilSettings, paths: &Paths) -> bool {
    let p = |t: String| control::out_line(&t);
    let path = s.db_path();
    let label = s.source_label();
    p(format!("データ      : {label} {path}"));
    if s.data_source != "dump_file" && !std::path::Path::new(&path).is_file() {
        p("  DB ファイル: 見つからない／アクセス不可".into());
        return false;
    }
    if s.data_source == "sqlite" {
        for (suffix, text) in [("-journal", "書き込み中、または書き込み途中で止まった跡（-journal）があります"), ("-wal", "WAL モードのファイル（-wal）があります。共有フォルダーでは DELETE モードを推奨")] {
            if std::path::Path::new(&format!("{path}{suffix}")).exists() {
                p(format!("  注意: {text}"));
            }
        }
        if file_signature(&path).is_some_and(|x| x.2 < 0) {
            p("  注意: SQLite のファイルとして認識できません（先頭の形式が違います）".into());
        }
    }
    match Source::from_settings(s, paths, &Log::none()).read(&path, &s.table_name) {
        Ok(t) => {
            let journal = if t.journal_mode.is_empty() { String::new() } else { format!("（journal_mode={}・読み取り専用）", t.journal_mode) };
            p(format!("  {label} 読込: OK  {} 件 / {} 項目 / {} ms{journal}", t.rows.len(), t.fields.len(), t.read_ms));
            p(format!("  項目: {}", t.fields.join(", ")));
            for w in &t.warnings {
                p(format!("  注意: {w}"));
            }
        }
        Err(e) => {
            p(format!("  {label} 読込: NG  段階={} / {}{}", e.stage, e.description, e.suffix()));
            return false;
        }
    }
    if s.data_source != "sqlite" {
        return true;
    }
    // 壊れていないか(読み取り専用の簡易検査)
    let check = sqlite::open(&path, Duration::from_secs_f64(s.sqlite_busy_timeout_sec)).and_then(|c| {
        let mut st = c.prepare("PRAGMA quick_check")?;
        let rows = st.query_map([], |r| r.get::<_, String>(0))?.collect::<Result<Vec<_>, _>>()?;
        Ok(rows)
    });
    match check {
        Ok(r) if r == ["ok"] => p("  整合性（quick_check）: OK".into()),
        Ok(r) => {
            p(format!("  整合性（quick_check）: NG  {}", r.into_iter().take(5).collect::<Vec<_>>().join(" / ")));
            return false;
        }
        Err(e) => p(format!("  整合性（quick_check）: 確認できません  {e}")),
    }
    true
}
