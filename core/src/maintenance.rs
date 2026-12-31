//! マスタ整備: 取り込んだ CSV の保持(取込 → 処理 → 保存)
use std::path::PathBuf;
use std::sync::{Arc, Mutex};

use serde_json::{json, Value};

use crate::app;
use crate::config::MaintSettings;
use crate::csvio;
use crate::logout::Log;
use crate::pyjson;
use crate::sheet::{self, Outcome, Sheet, COL_12, COL_6, COL_93, COL_KEY};
use crate::vba::Engine;

pub struct Session {
    pub id: String,
    pub name: String,
    encoding: String,
    original: Vec<Vec<String>>,
    sheet: Sheet,
    history: Vec<Value>,
    saved: Vec<String>,
    /// 処理したあと、まだ保存していないか
    unsaved: bool,
}

impl Session {
    pub fn reset(&mut self) {
        self.sheet = Sheet { rows: self.original.clone() };
        self.history.push(json!({"op": "reset", "at": app::stamp("%H:%M:%S")}));
        self.unsaved = false;
    }
    pub fn info(&self) -> Value {
        json!({
            "sheet_id": self.id, "name": self.name, "encoding": self.encoding, "encoding_label": csvio::encoding_label(&self.encoding),
            "rows": self.sheet.rows.len(), "cols": self.sheet.max_col(), "original_rows": self.original.len(), "history": self.history, "saved": self.saved,
        })
    }
    pub fn preview(&self, offset: usize, limit: usize) -> Value {
        let width = self.sheet.max_col().max(COL_93);
        let total = self.sheet.rows.len();
        let end = total.min(offset.saturating_add(limit));
        let note = |c| match c {
            COL_6 => "6列目（判定）",
            COL_12 => "12列目（コイル判定）",
            COL_KEY => "88列目（キー）",
            COL_93 => "93列目（整形対象）",
            _ => "",
        };
        json!({
            "offset": offset, "limit": limit, "total": total,
            "columns": (1..=width).map(|c| json!({"index": c, "letter": sheet::column_letter(c), "note": note(c)})).collect::<Vec<_>>(),
            "rows": (offset + 1..=end).map(|r| json!({"row": r, "cells": (1..=width).map(|c| self.sheet.cell(r, c)).collect::<Vec<_>>()})).collect::<Vec<_>>(),
        })
    }
}

type Shared = Arc<Mutex<Session>>;

pub struct Maintenance {
    pub settings: MaintSettings,
    pub output_dir: PathBuf,
    engine: Arc<Engine>,
    log: Log,
    sessions: Mutex<Vec<(String, Shared)>>,
}

pub enum LoadError {
    /// 利用者に見せる理由
    Bad(String),
    /// 想定外(前の版と同じくサーバー内部エラーとして扱う)
    Internal(String),
}

impl Maintenance {
    pub fn new(settings: MaintSettings, output_dir: PathBuf, engine: Arc<Engine>, log: Log) -> Maintenance {
        Maintenance { settings, output_dir, engine, log, sessions: Mutex::default() }
    }
    fn list(&self) -> std::sync::MutexGuard<'_, Vec<(String, Shared)>> {
        self.sessions.lock().unwrap_or_else(|e| e.into_inner())
    }
    pub fn load(&self, name: &str, data: &[u8]) -> Result<Shared, LoadError> {
        if data.len() as i64 > self.settings.max_upload_mb * 1024 * 1024 {
            return Err(LoadError::Bad(format!("ファイルが大きすぎます（上限 {} MB）", self.settings.max_upload_mb)));
        }
        let (text, enc) = csvio::decode_bytes(data).map_err(LoadError::Bad)?;
        let rows = csvio::parse(&text).map_err(LoadError::Internal)?;
        let s = Session {
            id: app::hex_id(), name: name.into(), encoding: enc.into(), original: rows.clone(), sheet: Sheet { rows },
            history: Vec::new(), saved: Vec::new(), unsaved: false,
        };
        self.log.info(format!("[マスタ整備] 取込 {name} 行={} 列={} 文字コード={enc}", s.sheet.rows.len(), s.sheet.max_col()));
        let id = s.id.clone();
        let s = Arc::new(Mutex::new(s));
        let mut all = self.list();
        all.push((id, s.clone()));
        let over = all.len().saturating_sub(self.settings.sessions_max as usize);
        all.drain(..over);
        Ok(s)
    }
    pub fn get(&self, id: &str) -> Option<Shared> {
        self.list().iter().find(|(k, _)| k == id).map(|(_, s)| s.clone())
    }
    pub fn unsaved(&self, id: &str) -> bool {
        self.get(id).is_some_and(|s| s.try_lock().map(|s| s.unsaved).unwrap_or(true))
    }
    /// op は delete_rows / clean93
    pub fn run(&self, s: &mut Session, op: &str) -> Outcome {
        let m = &self.settings;
        let r = if op == "delete_rows" {
            sheet::delete_rows(&mut s.sheet, &self.engine, &m.duplicate_compare, &m.duplicate_scope)
        } else {
            sheet::clean93(&mut s.sheet, &self.engine, &m.narrow_mode)
        };
        let n = |k: &str| r.details[k].as_array().map_or(0, Vec::len);
        let h = json!({
            "op": op, "at": app::stamp("%H:%M:%S"), "message": r.message, "exited_early": r.message.is_none(),
            "deleted": n("deleted"), "duplicates": n("duplicates"), "changes": n("changes"),
        });
        self.log.info(format!("[マスタ整備] {op} 実行 {}", pyjson::log_text(&h)));
        s.unsaved |= n("deleted") + n("duplicates") + n("changes") > 0;
        s.history.push(h);
        r
    }
    pub fn save(&self, s: &mut Session) -> std::io::Result<Value> {
        let (path, enc, warnings) = csvio::save(&s.sheet.trimmed(), &self.output_dir, &s.name, &s.encoding)?;
        let shown = path.display().to_string();
        s.saved.push(shown.clone());
        s.unsaved = false;
        self.log.info(format!("[マスタ整備] 保存 {shown}（{enc}）"));
        Ok(json!({
            "path": shown, "folder": self.output_dir.display().to_string(), "encoding": enc,
            "encoding_label": csvio::encoding_label(&enc), "warnings": warnings,
        }))
    }
}
