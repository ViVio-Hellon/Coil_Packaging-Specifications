//! 包装仕様表示(VBA の UserForm「coilmaster」)の 1 画面分の処理
use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};

use crate::app;
use crate::config::CoilSettings;
use crate::logout::Log;
use crate::table::{Cell, Reader, Table};
use crate::vba::Engine;

const NYU: &str = "納入先名";
const YOTO: &str = "用途名";
const KUBUN: &str = "外装形態区分名";
const NO: &str = "包装仕様書№";
const URL_LABEL: &str = "lbl_v_url";
const MEMO: [&str; 2] = ["指導書ﾒｯｾｰｼﾞ1", "指導書ﾒｯｾｰｼﾞ2"];

/// 詳細 14 項目(項目名, 画面の欄)。"" は指導書メッセージ 1・2 をつないだもの
pub(crate) const DETAILS: [(&str, &str); 14] = [
    ("", "lbl_v_0"), ("外装形態1", "lbl_v_1"), ("外装形態2", "lbl_v_2"), ("外装形態3", "lbl_v_3"), ("外装形態4", "lbl_v_4"),
    ("内装形態1", "lbl_v_5"), ("内装形態2", "lbl_v_6"), ("内装形態3", "lbl_v_7"), ("内装形態4", "lbl_v_8"), ("内装単位1", "lbl_v_9"),
    (NO, URL_LABEL), ("修正履歴", "lbl_v_11"), ("作成日付", "lbl_v_12"), ("更新日付", "lbl_v_13"),
];

fn layout() -> Value {
    let rows = |items: &[(&str, &str)]| -> Value { items.iter().map(|(k, l)| json!({"key": k, "label": format!("lbl_v_{l}")})).collect() };
    json!([
        {"section": "指導書", "width": "full", "rows": rows(&[("メッセージ", "0")])},
        {"section": "外装", "width": "left", "rows": rows(&[("形態1", "1"), ("形態2", "2"), ("形態3", "3"), ("形態4", "4")])},
        {"section": "内装", "width": "right", "rows": rows(&[("形態1", "5"), ("形態2", "6"), ("形態3", "7"), ("形態4", "8"), ("単位1", "9")])},
        {"section": "管理情報", "width": "full", "rows": rows(&[("修正履歴", "11"), ("作成日付", "12"), ("更新日付", "13")])},
    ])
}

/// 画面に出す案内(MsgBox に当たるもの)
#[derive(Clone)]
pub struct Message {
    pub kind: &'static str,
    pub title: &'static str,
    pub text: String,
}

pub(crate) struct Row {
    pub data: usize,
    pub columns: Vec<String>,
}

/// 画面の中身に効く設定(変わったら開き直しが必要)
fn settings_key(s: &CoilSettings) -> [String; 4] {
    [s.db_path(), s.table_name.clone(), s.filter_nos.clone(), s.data_source.clone()]
}

pub struct Form {
    pub id: String,
    settings: CoilSettings,
    engine: Arc<Engine>,
    log: Log,
    data: Vec<Vec<Cell>>,
    /// 項目名 → 列(見分け方は VBA の Dictionary と同じ)
    fields: Vec<(String, usize)>,
    pub table: Option<Arc<Table>>,
    loaded_key: Option<[String; 4]>,
    pub load_ok: bool,
    search: String,
    pub(crate) lists: [Vec<Row>; 2],
    index: [i64; 2],
    missing: Vec<String>,
    pub(crate) captions: Map<String, Value>,
    summary: Value,
    pub messages: Vec<Message>,
    pub warnings: Vec<String>,
}

pub const ERR_ROW: &str = "選択した行が見つかりません。画面を再読込してください。";

impl Form {
    /// 画面を開く(一時保存が使えなければ DB から読む。refresh なら必ず読む)
    pub fn open(settings: &CoilSettings, reader: &Reader, engine: Arc<Engine>, log: Log, refresh: bool) -> Form {
        let mut f = Form {
            id: app::hex_id(), settings: settings.clone(), engine, log, data: Vec::new(), fields: Vec::new(), table: None, loaded_key: None,
            load_ok: false, search: String::new(), lists: [Vec::new(), Vec::new()], index: [-1, -1], missing: Vec::new(),
            captions: DETAILS.iter().map(|(_, l)| (l.to_string(), json!(""))).collect(), summary: Value::Null, messages: Vec::new(), warnings: Vec::new(),
        };
        f.log.info(format!("[coilmaster] 画面を開く{}", if refresh { "（最新に更新）" } else { "" }));
        let path = settings.db_path();
        f.log.info(format!("[LoadFromAccdb] パス={path}"));
        match reader.read(&path, &settings.table_name, refresh) {
            Ok(t) => f.load(t),
            Err(e) => {
                f.log.info(format!("[LoadFromAccdb] エラー Err={} / {}（段階={}）", e.number, e.description, e.stage));
                f.messages.push(Message { kind: "critical", title: "データを読み込めません", text: format!(
                    "包装仕様マスタ（{}）を読み込めませんでした。\n\n場所: {path}\nテーブル: {}\n内容: {}{}\n\nネットワークや共有フォルダーに接続できるか確認してください。場所が変わった場合は、マスタ整備画面の「包装仕様表示で使うデータの場所」で変更できます。",
                    settings.source_label(), settings.table_name, e.description, e.suffix()) });
                return f;
            }
        }
        f.build_lists();
        f.log.info(format!("[coilmaster] 準備完了 LB1={} LB2={}", f.lists[0].len(), f.lists[1].len()));
        f
    }

    fn load(&mut self, t: Arc<Table>) {
        self.loaded_key = Some(settings_key(&self.settings));
        for w in &t.warnings {
            self.log.warn(format!("[LoadFromAccdb] {w}"));
            self.warnings.push(w.clone());
        }
        for (i, name) in t.fields.iter().enumerate() {
            match self.fields.iter().position(|(k, _)| self.engine.dict_equals(k, name)) {
                Some(k) => self.fields[k].1 = i,
                None => self.fields.push((name.clone(), i)),
            }
        }
        self.log.info(format!("[LoadFromAccdb] 行数={} フィールド数={}", t.rows.len(), t.fields.len()));
        let missing: Vec<&str> = [NYU, YOTO, KUBUN, NO].into_iter().filter(|f| self.col(f).is_none()).collect();
        if !missing.is_empty() {
            let names = missing.join("、");
            self.messages.push(Message { kind: "exclamation", title: "項目が見つかりません",
                text: format!("包装仕様マスタに次の項目が見つかりません: {names}\n該当する欄は空欄で表示します。") });
            self.warnings.push(format!("項目なし: {names}"));
        }
        self.data = t.rows.clone();
        if let Some(c) = self.col(NYU) {
            let e = self.engine.clone();
            self.data.sort_by(|a, b| e.compare(text(&a[c]), text(&b[c]))); // 同じ名前は DB の順のまま
        }
        self.load_ok = true;
        if self.data.is_empty() {
            self.messages.push(Message { kind: "information", title: "データが 0 件です",
                text: format!("包装仕様マスタ（{}）にデータがありません。", self.settings.table_name) });
        }
        self.table = Some(t);
    }

    fn col(&self, name: &str) -> Option<usize> {
        self.fields.iter().find(|(k, _)| self.engine.dict_equals(k, name)).map(|(_, i)| *i)
    }
    fn val(&self, row: usize, name: &str) -> &str {
        self.col(name).map_or("", |c| text(&self.data[row][c]))
    }
    fn no(&self, row: usize) -> String {
        self.engine.trim(self.val(row, NO))
    }
    fn left_row(&self, r: usize) -> Row {
        Row { data: r, columns: vec![self.val(r, NYU).into(), self.val(r, YOTO).into(), self.val(r, KUBUN).into(), self.no(r)] }
    }

    fn build_lists(&mut self) {
        self.lists[0] = (0..self.data.len()).map(|r| self.left_row(r)).collect();
        if self.col(NO).is_none() {
            return;
        }
        let nos: Vec<String> = (0..self.data.len()).map(|r| self.no(r)).collect();
        for raw in self.settings.filter_nos.split(',') {
            let want = self.engine.trim(raw);
            if want.is_empty() {
                continue;
            }
            match nos.iter().position(|n| self.engine.equals(n, &want)) {
                Some(r) => {
                    let row = Row { data: r, columns: vec![self.val(r, NYU).into(), nos[r].clone()] };
                    self.lists[1].push(row);
                }
                None => self.missing.push(want),
            }
        }
        if !self.missing.is_empty() {
            self.log.info(format!("[BuildListBox] データに無い指定№: {}", self.missing.join(",")));
        }
    }

    pub fn filter(&mut self, keyword: &str) -> Value {
        self.search = keyword.into();
        let kw = self.engine.trim(keyword);
        let cols: Vec<usize> = self.settings.search_fields.iter().filter_map(|f| self.col(f)).collect();
        if self.index[0] >= 0 {
            self.log.info("[OnListChange] LB1 ListIndex=-1（検索で選択解除）");
        }
        self.index[0] = -1;
        self.lists[0] = (0..self.data.len())
            .filter(|&r| kw.is_empty() || cols.iter().any(|&c| self.engine.instr(text(&self.data[r][c]), &kw) > 0))
            .map(|r| self.left_row(r)).collect();
        // 探した文字(納入先名など)はログに残さない
        self.log.info(format!("[FilterLB1] kw=（{} 文字） 件数={}", kw.chars().count(), self.lists[0].len()));
        json!({"ok": true, "search_text": self.search, "total": self.data.len(), "lb1": columns(&self.lists[0]), "lb1_index": self.index[0]})
    }

    /// 一覧の選択(lb は 0 = 左 / 1 = 右)。Err は範囲外
    pub fn select(&mut self, lb: usize, i: i64) -> Result<Value, &'static str> {
        let changed = self.choose(lb, i)?;
        Ok(json!({"ok": true, "changed": changed, "captions": self.captions, "summary": self.summary, "lb1_index": self.index[0], "lb2_index": self.index[1]}))
    }
    /// 詳細 14 項目の値
    pub(crate) fn details(&self, row: usize) -> Vec<String> {
        let one = |field: &str| {
            if !field.is_empty() {
                return self.val(row, field).to_string();
            }
            let (a, b) = (self.val(row, MEMO[0]), self.val(row, MEMO[1]));
            if a.is_empty() || b.is_empty() { format!("{a}{b}") } else { format!("{a} {b}") }
        };
        DETAILS.iter().map(|(f, _)| one(f)).collect()
    }
    fn choose(&mut self, lb: usize, i: i64) -> Result<bool, &'static str> {
        if i == self.index[lb] {
            return Ok(false);
        }
        if i < -1 || i >= self.lists[lb].len() as i64 {
            return Err(ERR_ROW);
        }
        self.index[lb] = i;
        self.log.info(format!("[OnListChange] LB{} ListIndex={i}", lb + 1));
        if i < 0 {
            return Ok(false);
        }
        let raw = lb == 0 && self.settings.lb1_index_mode == "vba_raw_index"; // VBA の不具合の再現(照合用)
        let row = if raw { i as usize } else { self.lists[lb][i as usize].data };
        if row >= self.data.len() {
            return Ok(false);
        }
        for ((field, label), v) in DETAILS.into_iter().zip(self.details(row)) {
            // 値には納入先・作業者の名前が入りうるので、ログには№だけを残す
            let shown = if field == NO { v.clone() } else { format!("（{} 文字）", v.chars().count()) };
            self.log.info(format!("  [{}]={shown}", if field.is_empty() { "__指導書" } else { field }));
            self.captions.insert(label.into(), json!(v));
        }
        self.summary = json!({"nyu": self.val(row, NYU), "yoto": self.val(row, YOTO), "kubun": self.val(row, KUBUN), "no": self.no(row)});
        Ok(true)
    }

    /// 包装仕様書№のコピー → (写す文字, 開く URL)
    pub fn url_click(&self) -> Value {
        let t = self.engine.trim(self.captions[URL_LABEL].as_str().unwrap_or(""));
        self.log.info(format!("[OnLabel88Click] コピー値={t}"));
        json!({"ok": true, "copy_text": t, "url": self.settings.target_url})
    }

    /// 読んだあとで、DB・日付・設定が変わったか
    pub fn freshness(&self, reader: &Reader, now: &CoilSettings) -> Value {
        let today = app::stamp("%Y/%m/%d");
        let at = self.table.as_ref().map(|t| t.loaded_at.clone()).unwrap_or_default();
        json!({
            "ok": true, "loaded_at": at, "today": today,
            "master_changed": self.table.as_ref().and_then(|t| reader.is_changed(&self.settings.db_path(), t.signature)),
            "date_changed": !at.is_empty() && at.chars().take(10).collect::<String>() != today,
            "settings_changed": self.loaded_key.as_ref().is_some_and(|k| *k != settings_key(now)),
        })
    }

    pub fn state(&self, with_messages: bool) -> Value {
        let mut v = json!({
            "form_id": self.id, "caption": "コイル包装仕様マスタ", "load_ok": self.load_ok, "search_text": self.search,
            "search_fields": self.settings.search_fields, "lb1_headers": [NYU, YOTO, KUBUN, NO], "lb2_headers": [NYU, NO],
            "lb1": columns(&self.lists[0]), "lb1_index": self.index[0], "lb2": columns(&self.lists[1]), "lb2_index": self.index[1],
            "lb2_missing": self.missing, "total": self.data.len(), "captions": self.captions, "summary": self.summary, "layout": layout(),
            "url_hint": "クリックで包装仕様書№をコピーして閲覧画面を開きます", "target_url": self.settings.target_url,
        });
        if let Some(t) = &self.table {
            v["data_info"] = json!({
                "source": t.source, "rows": t.rows.len(), "fields": t.fields.len(), "read_ms": t.read_ms, "loaded_at": t.loaded_at,
                "warnings": self.warnings, "label": self.settings.source_label(), "journal_mode": t.journal_mode,
            });
        }
        v["freshness_check_sec"] = json!(self.settings.freshness_check_sec);
        if with_messages {
            v["messages"] = self.messages.iter().map(|m| json!({"kind": m.kind, "title": m.title, "text": m.text})).collect();
        }
        v["ok"] = json!(true);
        v
    }
}

fn text(c: &Cell) -> &str {
    c.as_deref().unwrap_or("")
}
fn columns(rows: &[Row]) -> Value {
    rows.iter().map(|r| json!(r.columns)).collect()
}

/// 開いている画面(古いものから捨てる)
#[derive(Default)]
pub struct Store(Mutex<HashMap<String, (Instant, Arc<Mutex<Form>>)>>);
const MAX_FORMS: usize = 30;
const IDLE: Duration = Duration::from_secs(12 * 3600);

impl Store {
    pub fn add(&self, f: Form) -> Arc<Mutex<Form>> {
        let mut s = self.0.lock().unwrap_or_else(|e| e.into_inner());
        s.retain(|_, (at, _)| at.elapsed() < IDLE);
        let id = f.id.clone();
        let f = Arc::new(Mutex::new(f));
        s.insert(id, (Instant::now(), f.clone()));
        while s.len() > MAX_FORMS {
            let Some(old) = s.iter().min_by_key(|(_, (at, _))| *at).map(|(k, _)| k.clone()) else { break };
            s.remove(&old);
        }
        f
    }
    pub fn get(&self, id: &str) -> Option<Arc<Mutex<Form>>> {
        let mut s = self.0.lock().unwrap_or_else(|e| e.into_inner());
        s.get_mut(id).map(|(at, f)| {
            *at = Instant::now();
            f.clone()
        })
    }
    pub fn remove(&self, id: &str) -> bool {
        self.0.lock().unwrap_or_else(|e| e.into_inner()).remove(id).is_some()
    }
}
