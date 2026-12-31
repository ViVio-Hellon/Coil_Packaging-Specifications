//! VBA を実際に動かした結果(基準データ)と、この版の答えを比べる。
//!
//! 基準データは tools\vba\modMigrationVerify.bas の ExportGoldenAll で作る。
//! 画面は VBA より良くした所があるので、ここでは「VBA と同じ条件」(検索は納入先名だけ・
//! 行の対応はそのまま・重複は 1～88 列・StrConv 経由の半角化)で、核になる判定を比べる。
use std::cmp::Ordering;
use std::path::Path;
use std::sync::Arc;

use crate::app::{self, Paths};
use crate::config::{self, CoilSettings, CompatSettings, MaintSettings};
use crate::control::out_line;
use crate::form::{Form, Row as FormRow, DETAILS};
use crate::logout::Log;
use crate::pyjson;
use crate::sheet::{self, Sheet};
use crate::table::{Reader, Source};
use crate::vba::Engine;

const INSTR: [&str; 2] = ["window", "nls_find"];
const STRCONV: [&str; 2] = ["ansi_roundtrip", "unicode"];
const DICT: [&str; 2] = ["text_compare", "ignore_case"];
const TRIM: [(&str, &str); 2] = [(" ", "半角空白のみ"), (" \u{3000}", "半角＋全角空白")];

type Rows = Vec<Vec<String>>;

fn unescape(t: &str) -> String {
    match t {
        "\\N" => return String::new(), // Null
        "\\#ERR" => return "#ERR".into(),
        _ => {}
    }
    let mut out = String::new();
    let mut it = t.chars();
    while let Some(c) = it.next() {
        if c != '\\' {
            out.push(c);
            continue;
        }
        match it.next() {
            Some('t') => out.push('\t'),
            Some('r') => out.push('\r'),
            Some('n') => out.push('\n'),
            Some(x) => out.push(x),
            None => out.push('\\'),
        }
    }
    out
}

fn read(dir: &Path, name: &str) -> Option<Rows> {
    let raw = std::fs::read(dir.join(name)).ok()?;
    let units = |le: bool| raw[2..].chunks_exact(2).map(|b| if le { u16::from_le_bytes([b[0], b[1]]) } else { u16::from_be_bytes([b[0], b[1]]) }).collect::<Vec<_>>();
    let text = if raw.starts_with(&[0xff, 0xfe]) {
        String::from_utf16_lossy(&units(true))
    } else if raw.starts_with(&[0xfe, 0xff]) {
        String::from_utf16_lossy(&units(false))
    } else {
        String::from_utf8_lossy(raw.strip_prefix(b"\xef\xbb\xbf").unwrap_or(&raw)).into_owned()
    };
    Some(text.split('\n').map(|l| l.strip_suffix('\r').unwrap_or(l)).filter(|l| !l.is_empty()).map(|l| l.split('\t').map(unescape).collect()).collect())
}

/// 見分けにくい文字も分かる書き方('\u3000' など)
fn repr(v: &str) -> String {
    let q = if v.contains('\'') && !v.contains('"') { '"' } else { '\'' };
    let mut out = String::from(q);
    for c in v.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == q => out.extend(['\\', c]),
            c if (c as u32) < 0x20 || (0x7f..=0xa0).contains(&(c as u32)) || c as u32 == 0xad => out.push_str(&format!("\\x{:02x}", c as u32)),
            '\u{2000}'..='\u{200f}' | '\u{2028}'..='\u{202f}' | '\u{205f}' | '\u{3000}' | '\u{feff}' | '\u{e000}'..='\u{f8ff}' => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push(q);
    out
}
fn show(v: &str) -> String {
    let t = repr(v);
    if t.chars().count() <= 60 { t } else { t.chars().take(57).collect::<String>() + "…'" }
}
fn tuple(r: Option<&[String]>) -> String {
    r.map_or("None".into(), |r| format!("({})", r.iter().map(|v| repr(v)).collect::<Vec<_>>().join(", ")))
}

struct Check {
    name: String,
    total: usize,
    ok: usize,
    samples: Vec<String>,
    /// 違っていても不合格にしない(参考)
    info: bool,
    skipped: String,
}
impl Check {
    fn new(name: impl Into<String>, info: bool) -> Check {
        Check { name: name.into(), total: 0, ok: 0, samples: Vec::new(), info, skipped: String::new() }
    }
    fn skip(name: &str, why: &str) -> Check {
        Check { skipped: why.into(), ..Check::new(name, false) }
    }
    fn add(&mut self, good: bool, limit: usize, detail: impl FnOnce() -> String) {
        self.total += 1;
        if good {
            self.ok += 1;
        } else if self.samples.len() < limit {
            self.samples.push(detail());
        }
    }
    fn passed(&self) -> bool {
        !self.skipped.is_empty() || self.info || self.ok == self.total
    }
}

pub struct Report {
    checks: Vec<Check>,
    notes: Vec<String>,
    recommend: Vec<String>,
}
impl Report {
    pub fn passed(&self) -> bool {
        self.checks.iter().all(Check::passed)
    }
    pub fn render(&self, dir: &str) -> String {
        let bar = "=".repeat(72);
        let mut l = vec![bar.clone(), "移植検証レポート（VBA の実行結果 ⇔ EXE）".into(), bar, format!("基準データ: {dir}"), format!("照合日時  : {}", app::stamp(app::DATETIME))];
        l.extend(self.notes.iter().map(|n| format!("  {n}")));
        l.push(String::new());
        for c in &self.checks {
            let (mark, sum) = if !c.skipped.is_empty() {
                ("[--]", format!("対象外: {}", c.skipped))
            } else {
                (if c.ok == c.total { "[OK]" } else if c.info { "[情報]" } else { "[NG]" }, format!("{} / {} 一致", c.ok, c.total))
            };
            l.push(format!("{mark} {:<34} {sum}", c.name));
            l.extend(c.samples.iter().map(|s| format!("       - {s}")));
        }
        l.push(String::new());
        if !self.recommend.is_empty() {
            l.push("推奨設定（config/vba_compat.json などをこの値にすると VBA との一致が増えます）".into());
            l.extend(self.recommend.iter().map(|r| format!("  {r}")));
            l.push(String::new());
        }
        l.push(format!("総合判定: {}", if self.passed() { "すべて一致" } else { "不一致あり（上の NG を確認してください）" }));
        l.join("\n")
    }
    /// 今の設定より一致の多いやり方があれば勧める
    fn advise(&mut self, checks: &[Check], names: &[&str], now: &str, text: impl Fn(&str) -> String) {
        let ok = |n: &str| names.iter().position(|x| *x == n).map_or(0, |i| checks[i].ok);
        let mut best = names[0];
        for n in names {
            if ok(n) > ok(best) {
                best = n;
            }
        }
        if ok(best) > ok(now) {
            self.recommend.push(text(best));
        }
    }
}

fn sign(o: Ordering) -> i64 {
    o as i64
}
fn at(r: &[String], i: usize) -> &str {
    r.get(i).map_or("", String::as_str)
}
fn num(r: &[String], i: usize) -> i64 {
    at(r, i).parse().unwrap_or(i64::MIN)
}

struct Ctx<'a> {
    dir: &'a Path,
    compat: &'a CompatSettings,
    limit: usize,
}
impl Ctx<'_> {
    fn engine(&self, f: impl FnOnce(&mut CompatSettings)) -> Result<Engine, String> {
        let mut c = self.compat.clone();
        f(&mut c);
        Engine::new(&c)
    }

    fn functions(&self, rep: &mut Report) -> Result<(), String> {
        let n = self.limit;
        let cur = self.compat;
        let Some(rows) = read(self.dir, "compare.tsv") else {
            rep.checks.push(Check::skip("StrComp/InStr/Dictionary", "compare.tsv がありません"));
            return Ok(());
        };
        let base = self.engine(|_| {})?;
        let mut cmp = Check::new("StrComp(vbTextCompare)", false);
        let mut bin = Check::new("StrComp(vbBinaryCompare)", false);
        let mut dict: Vec<Check> = DICT.iter().map(|m| Check::new(format!("Dictionary(TextCompare).Exists [{m}]"), *m != cur.dict_mode)).collect();
        let mut instr: Vec<Check> = INSTR.iter().map(|m| Check::new(format!("InStr(vbTextCompare) [{m}]"), *m != cur.instr_mode)).collect();
        let de = DICT.iter().map(|m| self.engine(|c| c.dict_mode = m.to_string())).collect::<Result<Vec<_>, _>>()?;
        let ie = INSTR.iter().map(|m| self.engine(|c| c.instr_mode = m.to_string())).collect::<Result<Vec<_>, _>>()?;
        for r in &rows {
            let (a, b) = (at(r, 0), at(r, 1));
            let (wc, wi, wb, wd) = (num(r, 2), num(r, 3), num(r, 4), at(r, 5) == "1");
            let got = sign(base.compare(a, b));
            cmp.add(got == wc, n, || format!("{} vs {}: VBA={wc} EXE={got}", show(a), show(b)));
            let got = sign(a.encode_utf16().cmp(b.encode_utf16()));
            bin.add(got == wb, n, || format!("{} vs {}: VBA={wb} EXE={got}", show(a), show(b)));
            for (c, e) in dict.iter_mut().zip(&de) {
                let got = e.dict_equals(a, b);
                let t = |v: bool| if v { "True" } else { "False" };
                c.add(got == wd, n, || format!("{} / {}: VBA={} EXE={}", show(a), show(b), t(wd), t(got)));
            }
            for (c, e) in instr.iter_mut().zip(&ie) {
                let got = e.instr(a, b) as i64;
                c.add(got == wi, n, || format!("InStr({}, {}): VBA={wi} EXE={got}", show(a), show(b)));
            }
        }
        rep.advise(&instr, &INSTR, &cur.instr_mode, |b| format!("vba_compat.json: \"instr_mode\": \"{b}\""));
        rep.advise(&dict, &DICT, &cur.dict_mode, |b| format!("vba_compat.json: \"dict_mode\": \"{b}\"（項目名の照合）"));
        rep.checks.extend([cmp, bin].into_iter().chain(dict).chain(instr));

        let Some(rows) = read(self.dir, "strconv_trim.tsv") else { return Ok(()) };
        let mut conv: Vec<Check> = STRCONV.iter().map(|m| Check::new(format!("StrConv(vbNarrow) [{m}]"), *m != cur.strconv_mode)).collect();
        let ce = STRCONV.iter().map(|m| self.engine(|c| c.strconv_mode = m.to_string())).collect::<Result<Vec<_>, _>>()?;
        let mut trim: Vec<Check> = TRIM.iter().map(|(k, v)| Check::new(format!("Trim [{v}]"), *k != cur.trim_chars)).collect();
        for r in &rows {
            let (a, wc, wt) = (at(r, 0), at(r, 1), at(r, 2));
            for (c, e) in conv.iter_mut().zip(&ce) {
                let got = e.strconv_narrow(a);
                c.add(got == wc, n, || format!("{}: VBA={} EXE={}", show(a), show(wc), show(&got)));
            }
            for (c, (chars, _)) in trim.iter_mut().zip(TRIM) {
                let got = a.trim_matches(|x| chars.contains(x));
                c.add(got == wt, n, || format!("{}: VBA={} EXE={}", show(a), show(wt), show(got)));
            }
        }
        rep.advise(&conv, &STRCONV, &cur.strconv_mode, |b| format!("vba_compat.json: \"strconv_mode\": \"{b}\""));
        rep.advise(&trim, &[TRIM[0].0, TRIM[1].0], &cur.trim_chars, |b| format!("vba_compat.json: \"trim_chars\": \"{}\"", b.replace('\u{3000}', "\\u3000")));
        rep.checks.extend(conv.into_iter().chain(trim));
        Ok(())
    }

    fn sheets(&self, rep: &mut Report, eng: &Engine, compare: &str) {
        let n = self.limit;
        rep.checks.push(match read(self.dir, "clean93.tsv") {
            None => Check::skip("SuperCleanColumn93（1セル変換）", "clean93.tsv がありません"),
            Some(rows) => {
                let mut c = Check::new("SuperCleanColumn93（1セル変換）", false);
                for r in &rows {
                    let got = if at(r, 0).is_empty() { String::new() } else { sheet::clean_revision(at(r, 0), eng, "vba") };
                    c.add(got == at(r, 1), n, || format!("{}: VBA={} EXE={}", show(at(r, 0)), show(at(r, 1)), show(&got)));
                }
                c
            }
        });
        let sheet = |rows: Rows| Sheet { rows: rows.into_iter().map(|r| r.into_iter().skip(1).collect()).collect() };
        let name = "DeleteRowsWithMultipleConditions";
        rep.checks.push(match (read(self.dir, "deleterows_in.tsv"), read(self.dir, "deleterows_out.tsv")) {
            (Some(i), Some(o)) => {
                let mut s = sheet(i);
                sheet::delete_rows(&mut s, eng, compare, "excel_range");
                same_sheet(name, &s, &sheet(o), n)
            }
            _ => Check::skip(name, "deleterows_in/out.tsv がありません"),
        });
        let Some(i) = read(self.dir, "sheet_in.tsv") else { return };
        let want = |f: &str| sheet(read(self.dir, f).unwrap_or_default());
        let mut s = sheet(i);
        sheet::delete_rows(&mut s, eng, compare, "excel_range");
        rep.checks.push(same_sheet("実データ: 条件削除・重複削除", &s, &want("sheet_after_delete.tsv"), n));
        sheet::clean93(&mut s, eng, "vba");
        rep.checks.push(same_sheet("実データ: 93列目の整形", &s, &want("sheet_out.tsv"), n));
        rep.notes.push("実データの 93 列目は Excel が日付に自動変換して書き戻すため、「2021/1/5」と「2021/01/05」のような表記差は Excel 側の型変換です（改善点と確認事項 D）".into());
    }

    fn form(&self, rep: &mut Report, settings: &CoilSettings, reader: &Reader) -> Result<(), String> {
        let n = self.limit;
        let Some(lb1) = read(self.dir, "lb1_initial.tsv") else {
            rep.checks.push(Check::skip("coilmaster 画面", "lb1_initial.tsv がありません（ExportFormGolden が失敗した可能性。errors.tsv を確認）"));
            return Ok(());
        };
        let mut s = settings.clone();
        s.lb1_index_mode = "vba_raw_index".into();
        s.search_fields = vec!["納入先名".into()];
        let mut f = Form::open(&s, reader, Arc::new(self.engine(|_| {})?), Log::none(), false);
        rep.notes.extend(f.messages.iter().map(|m| format!("EXE 側の初期化メッセージ: {} {}", m.title, m.text)));
        if !f.load_ok {
            rep.checks.push(Check::skip("coilmaster 画面", "EXE 側でデータを読み込めませんでした"));
            return Ok(());
        }
        let cut = |r: &FormRow| r.columns.iter().take(3).cloned().collect::<Vec<_>>(); // VBA の左の一覧は 3 列
        let mine: Rows = f.lists[0].iter().map(cut).collect();
        let cols = |r: &Vec<String>, k: usize| r.iter().skip(1).take(k).cloned().collect::<Vec<_>>();
        let vba: Rows = lb1.iter().map(|r| cols(r, 3)).collect();
        if mine.len() != vba.len() {
            rep.notes.push(format!("件数が違います（VBA={}, EXE={}）。基準データ作成後に Access が更新された可能性があります", vba.len(), mine.len()));
        }
        let list = |name: &str, got: &Rows, want: &Rows| {
            let mut c = Check::new(name, false);
            for i in 0..got.len().max(want.len()) {
                let (g, w) = (got.get(i).map(Vec::as_slice), want.get(i).map(Vec::as_slice));
                c.add(g == w, n, || format!("{i} 行目: VBA={} EXE={}", tuple(w), tuple(g)));
            }
            c
        };
        rep.checks.push(list("LB1 並び順（納入先名ソート）", &mine, &vba));
        let want: Rows = read(self.dir, "lb2.tsv").unwrap_or_default().iter().map(|r| cols(r, 2)).collect();
        rep.checks.push(list("LB2（指定 包装仕様書№）", &f.lists[1].iter().map(|r| r.columns.clone()).collect(), &want));

        let mut c = Check::new("詳細表示（14 項目 × 全行）", false);
        for r in read(self.dir, "details.tsv").unwrap_or_default() {
            let (lb, idx) = (at(&r, 0), num(&r, 1));
            let got = match lb {
                "0" => Some(vec![String::new(); 14]),
                "1" | "2" => f.lists[usize::from(lb == "2")].get(idx as usize).map(|x| f.details(x.data)),
                _ => None,
            };
            c.add(got.as_deref() == Some(r.get(2..).unwrap_or(&[])), n, || format!("LB{lb} {idx} 行目: {}", captions_diff(r.get(2..).unwrap_or(&[]), got.as_deref())));
        }
        rep.checks.push(c);

        // この版は検索を良くしてある(表記ゆれに強い)ので、VBA との差は参考にする
        let cur = self.compat.instr_mode.as_str();
        let other = INSTR.into_iter().find(|m| *m != cur).unwrap_or(INSTR[0]);
        let alt_engine = self.engine(|c| c.instr_mode = other.into())?;
        let mut chk = Check::new(format!("検索 FilterLB1（{cur}）"), true);
        let mut alt = Check::new(format!("検索 FilterLB1（{other}）"), true);
        let mut sel = Check::new("検索後に先頭行を選択した時の詳細（VBA 再現モード）", false);
        let mut bug = Check::new("参考: 検索後の選択で正しい行が出た数", true);
        let chosen = read(self.dir, "filter_select.tsv").unwrap_or_default();
        for r in read(self.dir, "filter.tsv").unwrap_or_default() {
            let (kw, count) = (at(&r, 1).to_string(), num(&r, 2));
            let want: Vec<String> = at(&r, 3).split(',').filter(|x| !x.is_empty()).map(str::to_string).collect();
            f.filter(&kw);
            let now: Rows = f.lists[0].iter().map(cut).collect();
            chk.add(greedy(&now, &mine) == want && count == now.len() as i64, n, || format!("kw={}: VBA={count}件 EXE={}件", show(&kw), now.len()));
            let hits: Vec<String> = mine.iter().enumerate().filter(|(_, x)| kw.is_empty() || alt_engine.instr(&x[0], &kw) > 0).map(|(i, _)| i.to_string()).collect();
            alt.add(hits == want, n, || format!("kw={}: VBA={count}件 {other}={}件", show(&kw), hits.len()));
            // 同じ番号が 2 度あるときは後の方
            let Some(w) = chosen.iter().rev().find(|x| at(x, 0) == at(&r, 0)) else { continue };
            let Some(first) = f.lists[0].first() else { continue };
            let (data, shown) = (first.data, first.columns[0].clone());
            let _ = f.select(0, 0);
            let got: Vec<String> = DETAILS.iter().map(|(_, l)| f.captions[*l].as_str().unwrap_or("").to_string()).collect();
            let w = w.get(2..).unwrap_or(&[]);
            sel.add(got == w, n, || format!("kw={}: {}", show(&kw), captions_diff(w, Some(&got))));
            bug.add(data == 0, n, || format!("kw={}: 選択した「{shown}」ではなく先頭行「{}」の内容を表示", show(&kw), mine.first().map_or("", |x| &x[0])));
        }
        rep.checks.extend([chk, alt, sel, bug]);
        rep.notes.push("検索は Web 版で改善（用途名・№も対象、表記ゆれに強い一致）しているため、VBA との差は[情報]として表示します".into());
        Ok(())
    }
}

/// 絞った一覧の各行が、最初の一覧の何行目か(上から順に当てはめる)
fn greedy(rows: &Rows, initial: &Rows) -> Vec<String> {
    let mut p = 0;
    rows.iter().map(|r| {
        while p < initial.len() && initial[p] != *r {
            p += 1;
        }
        p += 1;
        if p > initial.len() { p = initial.len(); "?".into() } else { (p - 1).to_string() }
    }).collect()
}

fn same_sheet(name: &str, got: &Sheet, want: &Sheet, limit: usize) -> Check {
    let (g, w) = (got.trimmed(), want.trimmed());
    let mut chk = Check::new(name, false);
    for r in 0..g.len().max(w.len()) {
        let (a, b) = (g.get(r).map_or(&[][..], Vec::as_slice), w.get(r).map_or(&[][..], Vec::as_slice));
        let diff: Vec<usize> = (0..a.len().max(b.len())).filter(|&c| at(a, c) != at(b, c)).collect();
        chk.add(diff.is_empty(), limit, || {
            let t: Vec<String> = diff.iter().take(3).map(|&c| format!("{}列 VBA={} EXE={}", c + 1, show(at(b, c)), show(at(a, c)))).collect();
            format!("{} 行目: {}", r + 1, t.join("; "))
        });
    }
    chk
}

fn captions_diff(want: &[String], got: Option<&[String]>) -> String {
    let Some(got) = got else { return "EXE 側に該当行なし".into() };
    let out: Vec<String> = DETAILS.iter().zip(want.iter().zip(got)).filter(|(_, (w, g))| w != g).take(3)
        .map(|((f, _), (w, g))| format!("{} VBA={} EXE={}", if f.is_empty() { "__指導書" } else { f }, show(w), show(g))).collect();
    if out.is_empty() { "列数が違います".into() } else { out.join("; ") }
}

pub fn run(dir: &Path, limit: usize, coil: &CoilSettings, compat: &CompatSettings, maint: &MaintSettings, reader: &Reader) -> Result<Report, String> {
    let mut rep = Report { checks: Vec::new(), notes: Vec::new(), recommend: Vec::new() };
    if let Some(meta) = read(dir, "meta.tsv").filter(|m| !m.is_empty()) {
        let g = |k: &str| meta.iter().rev().find(|r| r.len() >= 2 && r[0] == k).map_or("None", |r| r[1].as_str()).to_string();
        rep.notes.push(format!("基準データ作成: {} / Excel {} / {}", g("exported_at"), g("excel_version"), g("os")));
    }
    rep.notes.extend(read(dir, "errors.tsv").unwrap_or_default().iter().map(|e| format!("VBA 側のエラー: {} Err={} {}", at(e, 0), at(e, 1), at(e, 2))));
    let ctx = Ctx { dir, compat, limit };
    let eng = ctx.engine(|_| {})?;
    rep.notes.push(format!("EXE 側の文字列処理: {}", pyjson::log_text(&eng.describe())));
    if !eng.is_native() {
        rep.notes.push("※ Windows NLS API を使っていません。照合はラインPC（Windows）で実行してください".into());
    }
    ctx.functions(&mut rep)?;
    ctx.sheets(&mut rep, &eng, &maint.duplicate_compare);
    ctx.form(&mut rep, coil, reader)?;
    Ok(rep)
}

/// `--verify <フォルダー> [--report ファイル] [--show 件数]`。0 = すべて一致 / 1 = 不一致あり / 2 = 実行できない
pub fn main(args: &[String]) -> i32 {
    let opt = |k: &str| args.iter().position(|a| a == k).and_then(|i| args.get(i + 1));
    let Some(dir) = args.first().map(Path::new).filter(|d| d.is_dir()) else {
        out_line(&format!("フォルダーが見つかりません: {}", args.first().map_or("（指定なし）", String::as_str)));
        return 2;
    };
    let done = (|| -> Result<bool, String> {
        let e = |e: config::ConfigError| e.to_string();
        let (coil, compat, maint) = (config::load_coil().map_err(e)?, config::load_compat().map_err(e)?, config::load_maint().map_err(e)?);
        let paths = Paths::current().ensure();
        let reader = Reader::new(Source::from_settings(&coil, &paths, &Log::none()), 0.0, Log::none());
        let rep = run(dir, opt("--show").and_then(|v| v.parse().ok()).unwrap_or(20), &coil, &compat, &maint, &reader)?;
        let text = rep.render(&dir.display().to_string());
        let file = opt("--report").map(Into::into).unwrap_or_else(|| paths.work.join(format!("verify_report_{}.txt", app::stamp("%Y%m%d_%H%M%S"))));
        std::fs::write(&file, format!("\u{feff}{text}")).map_err(|e| format!("レポートを保存できません: {e}"))?;
        out_line(&text);
        out_line(&format!("\nレポート: {}", file.display()));
        Ok(rep.passed())
    })();
    match done {
        Ok(ok) => i32::from(!ok),
        Err(e) => {
            out_line(&e);
            2
        }
    }
}
