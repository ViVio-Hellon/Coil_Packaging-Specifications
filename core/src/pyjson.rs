//! JSON の書き方を前の版(Python の json.dumps, ensure_ascii=False)とそろえる
use serde::Serialize;
use serde_json::ser::Formatter;
use serde_json::Value;
use std::io::{self, Write};

struct Py;
impl Formatter for Py {
    fn begin_array_value<W: ?Sized + Write>(&mut self, w: &mut W, first: bool) -> io::Result<()> {
        if first { Ok(()) } else { w.write_all(b", ") }
    }
    fn begin_object_key<W: ?Sized + Write>(&mut self, w: &mut W, first: bool) -> io::Result<()> {
        if first { Ok(()) } else { w.write_all(b", ") }
    }
    fn begin_object_value<W: ?Sized + Write>(&mut self, w: &mut W) -> io::Result<()> {
        w.write_all(b": ")
    }
}

pub fn dumps(v: &Value) -> String {
    let mut out = Vec::new();
    let mut ser = serde_json::Serializer::with_formatter(&mut out, Py);
    let _ = v.serialize(&mut ser);
    String::from_utf8(out).unwrap_or_default()
}

/// ensure_ascii=True(HTML の属性に入れるもの)
pub fn dumps_ascii(v: &Value) -> String {
    let mut out = String::new();
    for c in dumps(v).chars() {
        if c.is_ascii() {
            out.push(c);
        } else {
            let mut b = [0u16; 2];
            for u in c.encode_utf16(&mut b) {
                out.push_str(&format!("\\u{u:04x}"));
            }
        }
    }
    out
}

/// 小数第1位に丸める(Python の round(x, 1))
pub fn round1(x: f64) -> f64 {
    format!("{x:.1}").parse().unwrap_or(x)
}

/// Python の repr(float)
pub fn float_repr(x: f64) -> String {
    if x.is_nan() {
        return "nan".into();
    }
    if x.is_infinite() {
        return if x > 0.0 { "inf".into() } else { "-inf".into() };
    }
    let mut sci = format!("{x:e}"); // 最短の桁
    // 最短の候補が 2 つ並んだとき(ちょうど真ん中)は、偶数の側を選ぶ
    let digits = sci.split('e').next().unwrap_or("").chars().filter(char::is_ascii_digit).count();
    let even = format!("{x:.*e}", digits.saturating_sub(1));
    if even.parse() == Ok(x) {
        sci = even;
    }
    let (mant, exp) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    if (-4..16).contains(&exp) {
        let (sign, mant) = mant.strip_prefix('-').map_or(("", mant), |m| ("-", m));
        let d = mant.replace('.', "");
        let point = exp + 1; // 小数点の位置
        let (whole, frac) = if point <= 0 {
            ("0".to_string(), "0".repeat(-point as usize) + &d)
        } else if d.len() <= point as usize {
            (d.clone() + &"0".repeat(point as usize - d.len()), "0".to_string())
        } else {
            (d[..point as usize].to_string(), d[point as usize..].to_string())
        };
        format!("{sign}{whole}.{frac}")
    } else {
        format!("{mant}e{}{:02}", if exp < 0 { '-' } else { '+' }, exp.abs())
    }
}

/// ログの 1 行に書く形(前の版と同じ見た目)
pub fn log_text(v: &Value) -> String {
    dumps(v).replace('"', "'").replace(": null", ": None").replace(": true", ": True").replace(": false", ": False")
}
