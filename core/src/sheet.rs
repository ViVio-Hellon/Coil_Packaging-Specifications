//! マスタ整備の処理(VBA の DeleteRowsWithMultipleConditions / SuperCleanColumn93)
use std::collections::HashSet;
use std::sync::OnceLock;

use regex::Regex;
use serde_json::{json, Value};

use crate::vba::{narrow_alnum, Engine};

pub const COL_6: usize = 6;
pub const COL_12: usize = 12;
/// 包装仕様書№
pub const COL_KEY: usize = 88;
/// 修正履歴
pub const COL_93: usize = 93;
const MSG_DELETE_DONE: &str = "全ての条件（空白・****・コイル以外・重複）の処理が完了しました。";
const MSG_CLEAN_DONE: &str = "93列目の複雑なパターンをすべて整理しました！";

pub fn column_letter(mut col: usize) -> String {
    let mut s = Vec::new();
    while col > 0 {
        s.insert(0, b'A' + ((col - 1) % 26) as u8);
        col = (col - 1) / 26;
    }
    String::from_utf8(s).unwrap_or_default()
}

/// 1 始まりの行・列で扱うシート。無いセルは ""
#[derive(Clone)]
pub struct Sheet {
    pub rows: Vec<Vec<String>>,
}

impl Sheet {
    pub fn max_col(&self) -> usize {
        self.rows.iter().map(Vec::len).max().unwrap_or(0)
    }
    pub fn cell(&self, r: usize, c: usize) -> &str {
        r.checked_sub(1).and_then(|r| self.rows.get(r)).and_then(|row| row.get(c - 1)).map(String::as_str).unwrap_or("")
    }
    fn set(&mut self, r: usize, c: usize, v: String) {
        let row = &mut self.rows[r - 1];
        if row.len() < c {
            if v.is_empty() {
                return;
            }
            row.resize(c, String::new());
        }
        row[c - 1] = v;
    }
    /// Cells(Rows.Count, c).End(xlUp).Row
    fn last_row(&self, c: usize) -> usize {
        (1..=self.rows.len()).rev().find(|&r| !self.cell(r, c).is_empty()).unwrap_or(1)
    }
    /// 末尾の空行・各行の末尾の空セルを除いた表(保存用)
    pub fn trimmed(&self) -> Vec<Vec<String>> {
        let mut rows = self.rows.clone();
        for r in rows.iter_mut() {
            while r.last().is_some_and(String::is_empty) {
                r.pop();
            }
        }
        while rows.last().is_some_and(Vec::is_empty) {
            rows.pop();
        }
        rows
    }
    /// 2 行目～last の、キーが前に出た行(1 行目は見出し)
    fn duplicates(&self, last: usize, exact: bool) -> Vec<usize> {
        let mut seen = HashSet::new();
        (2..=last).filter(|&r| {
            let k = self.cell(r, COL_KEY);
            !seen.insert(if exact { k.to_string() } else { k.to_lowercase() })
        }).collect()
    }
    fn drop_rows(&mut self, rows: &[usize]) {
        for &r in rows.iter().rev() {
            self.rows.remove(r - 1);
        }
    }
    /// Excel の RemoveDuplicates と同じく、1～88 列の中だけを上へ詰める
    fn squeeze(&mut self, last: usize, removed: &[usize]) {
        let keep: Vec<Vec<String>> = (2..=last).filter(|r| !removed.contains(r))
            .map(|r| (1..=COL_KEY).map(|c| self.cell(r, c).to_string()).collect()).collect();
        for r in 2..=last {
            for c in 1..=COL_KEY {
                self.set(r, c, keep.get(r - 2).map(|k| k[c - 1].clone()).unwrap_or_default());
            }
        }
    }
}

pub struct Outcome {
    /// VBA の完了メッセージ。処理する行が無いときは None
    pub message: Option<&'static str>,
    pub details: Value,
}

pub fn delete_rows(s: &mut Sheet, eng: &Engine, compare: &str, scope: &str) -> Outcome {
    let last = s.last_row(COL_KEY);
    if last < 2 {
        return Outcome { message: None, details: json!({"last_row": last, "deleted": [], "duplicates": []}) };
    }
    let mut deleted = Vec::new();
    let mut rows = Vec::new();
    for i in 2..=last {
        let key = eng.trim(s.cell(i, COL_KEY));
        let mut why = Vec::new();
        if key.is_empty() {
            why.push("88列目が空白");
        }
        if key == "****" {
            why.push("88列目が****");
        }
        if eng.trim(s.cell(i, COL_6)).is_empty() {
            why.push("6列目が空白");
        }
        if eng.trim(s.cell(i, COL_12)) != "コイル" {
            why.push("12列目がコイル以外");
        }
        if !why.is_empty() {
            deleted.push(json!({"row": i, "key": s.cell(i, COL_KEY), "reasons": why}));
            rows.push(i);
        }
    }
    s.drop_rows(&rows);
    let last2 = s.last_row(COL_KEY);
    let duplicates = s.duplicates(last2, compare == "exact");
    if scope == "excel_range" {
        if !duplicates.is_empty() {
            s.squeeze(last2, &duplicates);
        }
    } else {
        s.drop_rows(&duplicates);
    }
    Outcome {
        message: Some(MSG_DELETE_DONE),
        details: json!({
            "last_row": last, "deleted": deleted, "last_row_after_delete": last2, "duplicates": duplicates, "duplicate_scope": scope,
            "range_note": if scope == "row" { "重複行は行ごと削除しました" } else { "重複削除は 1～88 列の範囲内だけで行われ、89 列目以降は移動しません（Excel と同じ）" },
        }),
    }
}

/// 修正履歴の日付の書き方をそろえる(1 セル分)
pub fn clean_revision(text: &str, eng: &Engine, narrow_mode: &str) -> String {
    static RE: OnceLock<[Regex; 3]> = OnceLock::new();
    let [a, b, c] = RE.get_or_init(|| {
        [
            r"^([0-9]{4})([0-9]{2})([0-9]{2})",
            r"^([0-9]{4})[ ．,./、]+([0-9]{1,2})[ ．,./、]+([0-9]{1,2})",
            r"^([0-9]{4})[ \t\n\r\x0c\x0b]+([0-9]{1,2}/)",
        ].map(|p| Regex::new(p).unwrap())
    });
    let t = if narrow_mode == "intent" { narrow_alnum(text) } else { eng.strconv_narrow(text) };
    let t = a.replace(&t, "$1/$2/$3");
    let t = b.replace(&t, "$1/$2/$3");
    let t = c.replace(&t, "$1/$2");
    t.replace(" /", "/").replace("/ ", "/")
}

pub fn clean93(s: &mut Sheet, eng: &Engine, narrow_mode: &str) -> Outcome {
    let last = s.last_row(COL_93);
    if last < 2 {
        return Outcome { message: None, details: json!({"last_row": last, "changes": []}) };
    }
    let mut changes = Vec::new();
    for i in 2..=last {
        let before = s.cell(i, COL_93).to_string();
        if before.is_empty() {
            continue;
        }
        let after = clean_revision(&before, eng, narrow_mode);
        if after != before {
            changes.push(json!({"row": i, "before": before, "after": after}));
        }
        s.set(i, COL_93, after);
    }
    Outcome { message: Some(MSG_CLEAN_DONE), details: json!({"last_row": last, "changes": changes}) }
}
