//! CSV の読込・保存(マスタ整備)。読み方・書き方は前の版(Python の csv)と同じ
use std::path::{Path, PathBuf};

use crate::{app, cp932};

pub fn encoding_label(enc: &str) -> &str {
    match enc {
        "utf-8-sig" => "UTF-8（BOM付き）",
        "utf-8" => "UTF-8",
        "cp932" => "Shift_JIS（cp932）",
        other => other,
    }
}

pub fn decode_bytes(data: &[u8]) -> Result<(String, &'static str), String> {
    if let Some(rest) = data.strip_prefix(b"\xef\xbb\xbf") {
        return match std::str::from_utf8(rest) {
            Ok(s) => Ok((s.to_string(), "utf-8-sig")),
            Err(e) => Err(format!("文字コードを判定できません（UTF-8 として読めない位置があります: {} バイト目）", e.valid_up_to() + 4)),
        };
    }
    if let Ok(s) = std::str::from_utf8(data) {
        return Ok((s.to_string(), "utf-8"));
    }
    cp932::decode(data).map(|s| (s, "cp932")).map_err(|e| format!("文字コードを判定できません（UTF-8 / Shift_JIS 以外の可能性）: {e}"))
}

const FIELD_LIMIT: usize = 131_072;

/// Err は 1 つの欄が長すぎるとき
pub fn parse(text: &str) -> Result<Vec<Vec<String>>, String> {
    #[derive(PartialEq)]
    enum S { StartRecord, StartField, InField, InQuoted, QuoteInQuoted }
    let mut rows = Vec::new();
    let mut row: Vec<String> = Vec::new();
    let mut field = String::new();
    let mut len = 0usize;
    let mut st = S::StartRecord;
    let mut it = text.chars().peekable();
    while let Some(c) = it.next() {
        // 改行(\r\n・\n・\r)は 1 つにまとめて扱う。引用符の中ではそのまま残す
        let eol = c == '\n' || c == '\r';
        let crlf = c == '\r' && it.peek() == Some(&'\n');
        if crlf {
            it.next();
        }
        if eol && st != S::InQuoted {
            if st != S::StartRecord {
                row.push(std::mem::take(&mut field));
                len = 0;
            }
            rows.push(std::mem::take(&mut row));
            st = S::StartRecord;
            continue;
        }
        let mut add = |c: char| {
            field.push(c);
            len += 1;
            if len > FIELD_LIMIT { Err(format!("field larger than field limit ({FIELD_LIMIT})")) } else { Ok(()) }
        };
        match st {
            S::StartRecord | S::StartField => match c {
                '"' => st = S::InQuoted,
                ',' => {
                    row.push(String::new());
                    st = S::StartField;
                }
                _ => {
                    add(c)?;
                    st = S::InField;
                }
            },
            S::InField if c != ',' => add(c)?,
            S::InQuoted => {
                if c == '"' {
                    st = S::QuoteInQuoted;
                } else {
                    add(c)?;
                    if crlf {
                        add('\n')?;
                    }
                }
            }
            S::QuoteInQuoted if c == '"' => {
                add(c)?;
                st = S::InQuoted;
            }
            S::QuoteInQuoted if c != ',' => {
                add(c)?;
                st = S::InField;
            }
            S::InField | S::QuoteInQuoted => {
                row.push(std::mem::take(&mut field));
                len = 0;
                st = S::StartField;
            }
        }
    }
    if st != S::StartRecord {
        row.push(field);
        rows.push(row);
    }
    Ok(rows)
}

/// 行の列数をそろえ、\r\n で書く
pub fn to_text(rows: &[Vec<String>]) -> String {
    let width = rows.iter().map(Vec::len).max().unwrap_or(0);
    let mut out = String::new();
    for r in rows {
        for i in 0..width {
            if i > 0 {
                out.push(',');
            }
            let v = r.get(i).map(String::as_str).unwrap_or("");
            if v.contains([',', '"', '\r', '\n']) || (width == 1 && v.is_empty()) {
                out.push('"');
                out.push_str(&v.replace('"', "\"\""));
                out.push('"');
            } else {
                out.push_str(v);
            }
        }
        out.push_str("\r\n");
    }
    out
}

/// 保存名の元(フォルダ・拡張子・使えない文字を除いた 80 文字まで)
pub fn safe_stem(name: &str) -> String {
    let is_sep = |c: char| c == '/' || (cfg!(windows) && c == '\\');
    // pathlib の Path(name).name と同じ: 末尾の区切りと「.」だけの部分は無いものとする
    let name = name.split(is_sep).filter(|p| !p.is_empty() && *p != ".").next_back().unwrap_or("");
    let stem = match name.rfind('.') {
        Some(i) if i > 0 && i < name.len() - 1 && !name[..i].chars().all(|c| c == '.') => &name[..i],
        _ => name,
    };
    let stem = if stem.is_empty() { "sheet" } else { stem };
    let safe: String = stem.chars().map(|c| if (c as u32) < 0x20 || "\\/:*?\"<>|".contains(c) { '_' } else { c }).collect();
    let safe: String = safe.trim_matches([' ', '.']).chars().take(80).collect();
    if safe.is_empty() { "sheet".into() } else { safe }
}

/// 保存先のフォルダへ直接書く(画面からのダウンロードは使わない)。(パス, 文字コード, 注意)
pub fn save(rows: &[Vec<String>], out_dir: &Path, source: &str, enc: &str) -> std::io::Result<(PathBuf, String, Vec<String>)> {
    let text = to_text(rows);
    let with_bom = || [b"\xef\xbb\xbf", text.as_bytes()].concat();
    let mut warnings = Vec::new();
    let mut enc = enc.to_string();
    let data = match enc.as_str() {
        "utf-8" => text.clone().into_bytes(),
        "cp932" => cp932::encode(&text).unwrap_or_else(|| {
            warnings.push(format!("元の文字コード（{}）で表せない文字があるため UTF-8（BOM付き）で保存しました", encoding_label("cp932")));
            enc = "utf-8-sig".into();
            with_bom()
        }),
        _ => with_bom(),
    };
    std::fs::create_dir_all(out_dir)?;
    let base = format!("{}_整備済_{}", safe_stem(source), app::stamp("%Y%m%d_%H%M%S"));
    let mut path = out_dir.join(format!("{base}.csv"));
    let mut n = 1;
    while path.exists() {
        n += 1;
        path = out_dir.join(format!("{base}_{n}.csv"));
    }
    let tmp = PathBuf::from(format!("{}.tmp", path.display()));
    std::fs::write(&tmp, data)?;
    std::fs::rename(&tmp, &path)?;
    Ok((path, enc, warnings))
}
