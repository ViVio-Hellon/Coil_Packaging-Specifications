//! Shift_JIS(cp932)。前の版(Python の cp932)と同じ割り当てにする
use std::collections::HashMap;
use std::sync::OnceLock;

use encoding_rs::SHIFT_JIS;

/// 1 文字を cp932 に。表せなければ None
pub fn encode_char(c: char) -> Option<Vec<u8>> {
    match c as u32 {
        cp @ 0..=0x80 => return Some(vec![cp as u8]),
        cp @ 0xF8F0..=0xF8F3 => return Some(vec![[0xA0, 0xFD, 0xFE, 0xFF][(cp - 0xF8F0) as usize]]),
        0xA5 | 0x203E => return None,
        0xA2 => return Some(vec![0x81, 0x91]),
        0xA3 => return Some(vec![0x81, 0x92]),
        0xAC => return Some(vec![0x81, 0xCA]),
        0x2016 => return Some(vec![0x81, 0x61]),
        0x2212 => return Some(vec![0x81, 0x7C]),
        0x301C => return Some(vec![0x81, 0x60]),
        // 外字(U+E000～U+E757)
        cp @ 0xE000..=0xE757 => {
            let (hi, lo) = ((cp - 0xE000) / 188, (cp - 0xE000) % 188);
            return Some(vec![0xF0 + hi as u8, (if lo < 0x3F { lo + 0x40 } else { lo + 0x41 }) as u8]);
        }
        _ => {}
    }
    let mut b = [0u8; 4];
    let (bytes, _, bad) = SHIFT_JIS.encode(c.encode_utf8(&mut b));
    if bad {
        return None;
    }
    // IBM 拡張文字は、前の版と同じく NEC 選定の側(0xED・0xEE)で書く
    if bytes[0] >= 0xFA && bytes.len() == 2 {
        if let Some(v) = nec().get(&c) {
            return Some(v.to_vec());
        }
    }
    Some(bytes.into_owned())
}

fn nec() -> &'static HashMap<char, [u8; 2]> {
    static MAP: OnceLock<HashMap<char, [u8; 2]>> = OnceLock::new();
    MAP.get_or_init(|| (0xED..=0xEEu8).flat_map(|a| (0x40..=0xFCu8).map(move |b| [a, b])).filter_map(|v| Some((decode_two(v[0], v[1])?, v))).collect())
}

pub fn encode(text: &str) -> Option<Vec<u8>> {
    let mut out = Vec::with_capacity(text.len());
    for c in text.chars() {
        out.extend(encode_char(c)?);
    }
    Some(out)
}

pub fn decode_one(b: u8) -> Option<char> {
    match b {
        0..=0x80 => Some(b as char),
        0xA0 => Some('\u{f8f0}'),
        0xA1..=0xDF => char::from_u32(0xFEC0 + b as u32),
        0xFD..=0xFF => char::from_u32(0xF8F1 + (b - 0xFD) as u32),
        _ => None,
    }
}

pub fn decode_two(a: u8, b: u8) -> Option<char> {
    let pair = [a, b];
    let (text, bad) = SHIFT_JIS.decode_without_bom_handling(&pair);
    let mut it = text.chars();
    let c = it.next()?;
    if bad || it.next().is_some() { None } else { Some(c) }
}

/// 読めない位置があれば、前の版と同じ文でエラーにする
pub fn decode(data: &[u8]) -> Result<String, String> {
    let mut out = String::with_capacity(data.len());
    let mut i = 0;
    while i < data.len() {
        if let Some(c) = decode_one(data[i]) {
            out.push(c);
            i += 1;
        } else if let Some(&b) = data.get(i + 1) {
            match decode_two(data[i], b) {
                Some(c) => out.push(c),
                None => return Err(format!("'cp932' codec can't decode byte 0x{:02x} in position {i}: illegal multibyte sequence", data[i])),
            }
            i += 2;
        } else {
            return Err(format!("'cp932' codec can't decode byte 0x{:02x} in position {i}: incomplete multibyte sequence", data[i]));
        }
    }
    Ok(out)
}
