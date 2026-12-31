//! VBA と同じ文字の比べ方・変換。
//!
//! | VBA                              | ここ                    | Windows API                       |
//! |----------------------------------|-------------------------|-----------------------------------|
//! | StrComp(a, b, vbTextCompare)     | Engine::compare         | CompareStringEx                   |
//! | InStr(1, s, kw, vbTextCompare)   | Engine::instr           | CompareStringEx / FindNLSStringEx |
//! | Scripting.Dictionary(CompareMode)| Engine::dict_equals     | CompareStringEx                   |
//! | StrConv(s, vbNarrow)             | Engine::strconv_narrow  | LCMapStringA / LCMapStringEx      |
//!
//! Windows 以外(試験・開発)と text_engine = "fallback" は近似。前の版の近似と同じ答えを返す。
use std::cmp::Ordering;
use std::collections::HashMap;
use std::sync::OnceLock;

use serde_json::{json, Value};
use unicode_normalization::UnicodeNormalization;

use crate::config::CompatSettings;
use crate::cp932;

pub struct Engine {
    native: Option<nls::Nls>,
    locale: String,
    instr_mode: String,
    strconv_mode: String,
    dict_mode: String,
    trim_chars: Vec<char>,
}

impl Engine {
    pub fn new(s: &CompatSettings) -> Result<Engine, String> {
        let native = if s.text_engine == "fallback" || !cfg!(windows) {
            None
        } else {
            match nls::Nls::open(&s.locale) {
                Ok(n) => Some(n),
                Err(e) if s.text_engine == "windows" => return Err(e),
                Err(_) => None,
            }
        };
        Ok(Engine {
            native, locale: s.locale.clone(), instr_mode: s.instr_mode.clone(), strconv_mode: s.strconv_mode.clone(),
            dict_mode: s.dict_mode.clone(), trim_chars: s.trim_chars.chars().collect(),
        })
    }

    pub fn is_native(&self) -> bool {
        self.native.is_some()
    }

    pub fn compare(&self, a: &str, b: &str) -> Ordering {
        match &self.native {
            Some(n) => n.compare(a, b),
            None => {
                let (x, y) = (norm(a), norm(b));
                (strip_voicing(&x), x).cmp(&(strip_voicing(&y), y))
            }
        }
    }

    pub fn equals(&self, a: &str, b: &str) -> bool {
        self.compare(a, b) == Ordering::Equal
    }

    /// 項目名の照らし合わせ(Scripting.Dictionary のキー)
    pub fn dict_equals(&self, a: &str, b: &str) -> bool {
        if self.dict_mode == "text_compare" {
            return self.equals(a, b);
        }
        match &self.native {
            Some(n) => n.ignore_case_equals(a, b),
            None => a.to_lowercase() == b.to_lowercase(),
        }
    }

    /// 1 始まりの位置。無ければ 0
    pub fn instr(&self, hay: &str, needle: &str) -> usize {
        if hay.is_empty() {
            return 0;
        }
        if needle.is_empty() {
            return 1;
        }
        let window = self.instr_mode == "window";
        if let Some(n) = &self.native {
            return if window { n.instr_window(hay, needle) } else { n.instr_find(hay, needle) };
        }
        if window {
            let h: Vec<char> = hay.chars().collect();
            let len = needle.chars().count();
            let target = norm(needle);
            (0..(h.len() + 1).saturating_sub(len)).find(|&i| norm(&h[i..i + len].iter().collect::<String>()) == target).map_or(0, |i| i + 1)
        } else {
            let h = norm(hay);
            h.find(&norm(needle)).map_or(0, |i| h[..i].chars().count() + 1)
        }
    }

    pub fn trim(&self, text: &str) -> String {
        text.trim_matches(&self.trim_chars[..]).to_string()
    }

    /// StrConv(s, vbNarrow)
    pub fn strconv_narrow(&self, text: &str) -> String {
        let ansi = self.strconv_mode == "ansi_roundtrip";
        if let Some(n) = &self.native {
            return if text.is_empty() { String::new() } else if ansi { n.narrow_ansi(text) } else { n.narrow_unicode(text) };
        }
        let mut out = String::new();
        for c in text.chars() {
            let mut c = c;
            if ansi {
                c = best_fit(c);
                if cp932::encode_char(c).is_none() {
                    out.push_str(if c as u32 > 0xFFFF { "??" } else { "?" });
                    continue;
                }
            }
            match to_half().get(&c) {
                Some(h) => out.push_str(h),
                None => out.push(c),
            }
        }
        out
    }

    pub fn describe(&self) -> Value {
        let mut v = json!({
            "engine": if self.native.is_some() { "windows-nls" } else { "fallback" },
            "instr_mode": self.instr_mode, "strconv_mode": self.strconv_mode, "dict_mode": self.dict_mode,
            "trim_chars": self.trim_chars.iter().map(|c| format!("U+{:04X}", *c as u32)).collect::<Vec<_>>(),
        });
        if self.native.is_some() {
            v["locale"] = json!(if self.locale.is_empty() { "(ユーザー既定)" } else { &self.locale });
        }
        v
    }
}

/// 全角の英数字・記号・空白だけを半角にする(カタカナや「、」はそのまま)
pub fn narrow_alnum(text: &str) -> String {
    text.chars().map(narrow_char).collect()
}
fn narrow_char(c: char) -> char {
    match c as u32 {
        cp @ 0xFF01..=0xFF5E => char::from_u32(cp - 0xFEE0).unwrap_or(c),
        0x3000 => ' ',
        _ => c,
    }
}

// ---------------------------------------------------------------------- 近似(前の版の FallbackEngine)
fn nfkc_one(s: &str) -> Option<char> {
    let mut it = s.nfkc();
    let c = it.next()?;
    if it.next().is_some() { None } else { Some(c) }
}

fn norm(text: &str) -> String {
    let t: Vec<char> = text.chars().collect();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < t.len() {
        let c = t[i];
        let mut push = narrow_char(c);
        match c as u32 {
            0xFF61..=0xFF9F => {
                let joined = t.get(i + 1).filter(|m| matches!(m, 'ﾞ' | 'ﾟ')).and_then(|m| nfkc_one(&format!("{c}{m}")));
                if let Some(x) = joined {
                    push = x;
                    i += 1;
                } else {
                    push = nfkc_one(&c.to_string()).unwrap_or(c);
                }
            }
            0xFFE0..=0xFFE6 => {
                for x in c.to_string().nfkc() {
                    out.push(x);
                }
                i += 1;
                continue;
            }
            _ => {}
        }
        out.push(push);
        i += 1;
    }
    let kana: String = out.chars().map(|c| match c as u32 {
        cp @ (0x3041..=0x3096 | 0x309D | 0x309E) => char::from_u32(cp + 0x60).unwrap_or(c),
        _ => c,
    }).collect();
    kana.to_lowercase()
}

fn strip_voicing(text: &str) -> String {
    text.nfd().filter(|c| !matches!(c, '\u{3099}' | '\u{309a}')).nfc().collect()
}

fn best_fit(c: char) -> char {
    match c {
        '〜' => '～', '−' => '－', '‖' => '∥', '¢' => '￠', '£' => '￡', '¬' => '￢', '¥' => '\\', '—' => '―', '\u{a0}' => ' ',
        _ => c,
    }
}

fn to_half() -> &'static HashMap<char, String> {
    static T: OnceLock<HashMap<char, String>> = OnceLock::new();
    T.get_or_init(|| {
        let mut m: HashMap<char, String> = HashMap::new();
        let ch = |c: u32| char::from_u32(c).unwrap();
        for cp in 0xFF61..0xFFA0 {
            if let Some(f) = nfkc_one(&ch(cp).to_string()) {
                m.entry(f).or_insert_with(|| ch(cp).to_string());
            }
        }
        for cp in 0xFF61..0xFF9E {
            for mark in ['ﾞ', 'ﾟ'] {
                let s = format!("{}{mark}", ch(cp));
                if let Some(f) = nfkc_one(&s) {
                    m.entry(f).or_insert(s);
                }
            }
        }
        for (k, v) in [('゛', "ﾞ"), ('゜', "ﾟ"), ('\u{3099}', "ﾞ"), ('\u{309a}', "ﾟ")] {
            m.insert(k, v.into());
        }
        for cp in 0xFF01..0xFF5F {
            m.insert(ch(cp), ch(cp - 0xFEE0).to_string());
        }
        for (k, v) in [('\u{3000}', " "), ('￠', "¢"), ('￡', "£"), ('￢', "¬"), ('￣', "¯"), ('￤', "¦"), ('￥', "¥"), ('￦', "₩"),
                       ('’', "'"), ('”', "\""), ('‘', "`")] {
            m.insert(k, v.into());
        }
        m
    })
}

// ---------------------------------------------------------------------- Windows の NLS(VBA と同じ API)
#[cfg(windows)]
mod nls {
    use std::cmp::Ordering;
    use std::ffi::c_void;
    use std::ptr::{null, null_mut};

    #[link(name = "kernel32")]
    extern "system" {
        fn CompareStringEx(locale: *const u16, flags: u32, a: *const u16, na: i32, b: *const u16, nb: i32, v: *const c_void, r: *const c_void, p: isize) -> i32;
        fn FindNLSStringEx(locale: *const u16, flags: u32, s: *const u16, ns: i32, v: *const u16, nv: i32, found: *mut i32, ver: *const c_void, r: *const c_void, p: isize) -> i32;
        fn LCMapStringEx(locale: *const u16, flags: u32, s: *const u16, ns: i32, d: *mut u16, nd: i32, ver: *const c_void, r: *const c_void, p: isize) -> i32;
        fn LCMapStringA(lcid: u32, flags: u32, s: *const u8, ns: i32, d: *mut u8, nd: i32) -> i32;
        fn WideCharToMultiByte(cp: u32, flags: u32, s: *const u16, ns: i32, d: *mut u8, nd: i32, def: *const u8, used: *mut i32) -> i32;
        fn MultiByteToWideChar(cp: u32, flags: u32, s: *const u8, ns: i32, d: *mut u16, nd: i32) -> i32;
        fn LocaleNameToLCID(name: *const u16, flags: u32) -> u32;
    }
    const IGNORE_CASE: u32 = 0x1;
    const TEXT_COMPARE: u32 = 0x1 | 0x0001_0000 | 0x0002_0000; // 大小・ひらがな/カタカナ・全角/半角を区別しない
    const FROM_START: u32 = 0x0040_0000;
    const HALFWIDTH: u32 = 0x0040_0000;

    pub struct Nls {
        locale: Option<Vec<u16>>,
        lcid: u32,
    }

    fn w(s: &str) -> Vec<u16> {
        s.encode_utf16().collect()
    }

    impl Nls {
        pub fn open(locale: &str) -> Result<Nls, String> {
            let mut n = Nls { locale: None, lcid: 0x0400 };
            if !locale.is_empty() {
                let mut name = w(locale);
                name.push(0);
                n.lcid = unsafe { LocaleNameToLCID(name.as_ptr(), 0) };
                if n.lcid == 0 {
                    return Err(format!("ロケール名が正しくありません: {locale}"));
                }
                n.locale = Some(name);
            }
            if n.cmp(TEXT_COMPARE, &w("a"), &w("A")) == 0 {
                return Err("CompareStringEx が使えません".into());
            }
            Ok(n)
        }
        fn name(&self) -> *const u16 {
            self.locale.as_ref().map_or(null(), |v| v.as_ptr())
        }
        /// 0 = 失敗、1 / 2 / 3 = 小 / 同 / 大
        fn cmp(&self, flags: u32, a: &[u16], b: &[u16]) -> i32 {
            unsafe { CompareStringEx(self.name(), flags, a.as_ptr(), a.len() as i32, b.as_ptr(), b.len() as i32, null(), null(), 0) }
        }
        pub fn compare(&self, a: &str, b: &str) -> Ordering {
            match self.cmp(TEXT_COMPARE, &w(a), &w(b)) {
                1 => Ordering::Less,
                3 => Ordering::Greater,
                2 => Ordering::Equal,
                _ => a.cmp(b),
            }
        }
        pub fn ignore_case_equals(&self, a: &str, b: &str) -> bool {
            self.cmp(IGNORE_CASE, &w(a), &w(b)) == 2
        }
        pub fn instr_window(&self, hay: &str, needle: &str) -> usize {
            let (h, n) = (w(hay), w(needle));
            h.windows(n.len()).position(|x| self.cmp(TEXT_COMPARE, x, &n) == 2).map_or(0, |i| i + 1)
        }
        pub fn instr_find(&self, hay: &str, needle: &str) -> usize {
            let (h, n) = (w(hay), w(needle));
            let mut found = 0;
            let i = unsafe { FindNLSStringEx(self.name(), FROM_START | TEXT_COMPARE, h.as_ptr(), h.len() as i32, n.as_ptr(), n.len() as i32, &mut found, null(), null(), 0) };
            if i < 0 { 0 } else { i as usize + 1 }
        }
        pub fn narrow_unicode(&self, text: &str) -> String {
            let s = w(text);
            unsafe {
                let n = LCMapStringEx(self.name(), HALFWIDTH, s.as_ptr(), s.len() as i32, null_mut(), 0, null(), null(), 0);
                let mut d = vec![0u16; n.max(0) as usize];
                let n = LCMapStringEx(self.name(), HALFWIDTH, s.as_ptr(), s.len() as i32, d.as_mut_ptr(), n, null(), null(), 0);
                String::from_utf16_lossy(&d[..n.max(0) as usize])
            }
        }
        /// VBA の StrConv は ANSI を経由する(Shift_JIS に無い文字は ? などになる)
        pub fn narrow_ansi(&self, text: &str) -> String {
            let s = w(text);
            unsafe {
                let n = WideCharToMultiByte(0, 0, s.as_ptr(), s.len() as i32, null_mut(), 0, null(), null_mut());
                let mut mb = vec![0u8; n.max(0) as usize];
                WideCharToMultiByte(0, 0, s.as_ptr(), s.len() as i32, mb.as_mut_ptr(), n, null(), null_mut());
                let k = LCMapStringA(self.lcid, HALFWIDTH, mb.as_ptr(), n, null_mut(), 0);
                let mut out = vec![0u8; k.max(0) as usize];
                let k = LCMapStringA(self.lcid, HALFWIDTH, mb.as_ptr(), n, out.as_mut_ptr(), k);
                let m = MultiByteToWideChar(0, 0, out.as_ptr(), k, null_mut(), 0);
                let mut d = vec![0u16; m.max(0) as usize];
                let m = MultiByteToWideChar(0, 0, out.as_ptr(), k, d.as_mut_ptr(), m);
                String::from_utf16_lossy(&d[..m.max(0) as usize])
            }
        }
    }
}

#[cfg(not(windows))]
mod nls {
    use std::cmp::Ordering;
    /// Windows 以外では作れない
    pub struct Nls(());
    impl Nls {
        pub fn open(_: &str) -> Result<Nls, String> {
            Err("Windows ではありません".into())
        }
        pub fn compare(&self, a: &str, b: &str) -> Ordering { a.cmp(b) }
        pub fn ignore_case_equals(&self, a: &str, b: &str) -> bool { a == b }
        pub fn instr_window(&self, _: &str, _: &str) -> usize { self.0; 0 }
        pub fn instr_find(&self, _: &str, _: &str) -> usize { 0 }
        pub fn narrow_unicode(&self, s: &str) -> String { s.into() }
        pub fn narrow_ansi(&self, s: &str) -> String { s.into() }
    }
}
