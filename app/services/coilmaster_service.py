"""コイル包装仕様マスタ（包装仕様表示画面）の業務ロジック。

VBA UserForm「coilmaster」の良い点はそのまま残し、不具合・使いにくい点は改善している。

残した点（VBA と同じ）
  * 画面を開いたとき包装仕様マスタを読む（一時保存は DB が変わっていなければ使う。SELECT * FROM コイル包装仕様マスタ）
  * 納入先名の並び順（Windows の日本語比較＝VBA の StrComp vbTextCompare、同名は DB の順）
  * 右の一覧「よく使う包装仕様書№」（FILTER_NOS の順、Trim、大小・全半角を区別せず一致、最初の行）
  * 詳細 14 項目と指導書メッセージの連結規則、包装仕様書№のクリックでコピー＋閲覧 URL
  * 選択が変わったときだけ詳細を更新、最後に選んだ一覧の行を表示

改善した点
  * 検索後に選んだ行と別の行の詳細が出る VBA の不具合を修正（既定 selected_row）
  * 検索は納入先名に加えて用途名・包装仕様書№も対象（設定 search_fields）。前後の空白は無視
  * 左一覧に包装仕様書№も表示し、詳細の上に「選択中の納入先・用途・区分・№」を表示
  * Access に接続できない・0 件・項目が無い場合は、VBA の実行時エラーではなく分かりやすい案内を表示
  * 右一覧に登録されていない№（データに無い№）を案内
"""
from __future__ import annotations

import logging
import threading
import time
import traceback
import uuid
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

from ..models.coil_master import ListRow, MasterTable, UiMessage
from ..repositories.access_repository import AccessReadError
from .vba_compat import TextEngine, VbaDictionary, cstr_nz, stable_sort_rows, vb_split

FORM_CAPTION = "コイル包装仕様マスタ"
F_NYU = "納入先名"
F_YOTO = "用途名"
F_KUBUN = "外装形態区分名"
F_NO = "包装仕様書№"
LBL_PFX = "lbl_v_"
URL_LBL = "lbl_v_url"
URL_HINT = "クリックで包装仕様書№をコピーして閲覧画面を開きます"
LB1_HEADERS = [F_NYU, F_YOTO, F_KUBUN, F_NO]
LB2_HEADERS = [F_NYU, F_NO]
SHIDOSHO_1 = "指導書ﾒｯｾｰｼﾞ1"
SHIDOSHO_2 = "指導書ﾒｯｾｰｼﾞ2"
REQUIRED_FIELDS = [F_NYU, F_YOTO, F_KUBUN, F_NO]

# 詳細 14 項目（フィールド名, 表示ラベル ID）。VBA の OnListChange の rows(13,1) と同じ
DETAIL_ROWS: List[Tuple[str, str]] = [
    ("__指導書", LBL_PFX + "0"),
    ("外装形態1", LBL_PFX + "1"),
    ("外装形態2", LBL_PFX + "2"),
    ("外装形態3", LBL_PFX + "3"),
    ("外装形態4", LBL_PFX + "4"),
    ("内装形態1", LBL_PFX + "5"),
    ("内装形態2", LBL_PFX + "6"),
    ("内装形態3", LBL_PFX + "7"),
    ("内装形態4", LBL_PFX + "8"),
    ("内装単位1", LBL_PFX + "9"),
    (F_NO, URL_LBL),
    ("修正履歴", LBL_PFX + "11"),
    ("作成日付", LBL_PFX + "12"),
    ("更新日付", LBL_PFX + "13"),
]

# 詳細欄の配置（包装仕様書№は詳細欄の上の「選択中」表示へ移動）
DETAIL_LAYOUT: List[Dict[str, Any]] = [
    {"section": "指導書", "width": "full", "rows": [
        {"key": "メッセージ", "label": LBL_PFX + "0"}]},
    {"section": "外装", "width": "left", "rows": [
        {"key": "形態1", "label": LBL_PFX + "1"},
        {"key": "形態2", "label": LBL_PFX + "2"},
        {"key": "形態3", "label": LBL_PFX + "3"},
        {"key": "形態4", "label": LBL_PFX + "4"}]},
    {"section": "内装", "width": "right", "rows": [
        {"key": "形態1", "label": LBL_PFX + "5"},
        {"key": "形態2", "label": LBL_PFX + "6"},
        {"key": "形態3", "label": LBL_PFX + "7"},
        {"key": "形態4", "label": LBL_PFX + "8"},
        {"key": "単位1", "label": LBL_PFX + "9"}]},
    {"section": "管理情報", "width": "full", "rows": [
        {"key": "修正履歴", "label": LBL_PFX + "11"},
        {"key": "作成日付", "label": LBL_PFX + "12"},
        {"key": "更新日付", "label": LBL_PFX + "13"}]},
]


class VbaError(Exception):
    """画面操作の誤り（範囲外の行など）。"""

    def __init__(self, number: int, description: str):
        super().__init__("Err=%s / %s" % (number, description))
        self.number = number
        self.description = description


ERR_SUBSCRIPT = (9, "選択した行が見つかりません。画面を再読込してください。")


def _label(settings) -> str:
    return getattr(settings, "source_label", "Access")


class CoilMasterForm:
    """1 画面分の状態。"""

    def __init__(self, settings, reader, engine: TextEngine, logger: logging.Logger):
        self.settings = settings
        self.reader = reader
        self.engine = engine
        self.log = logger
        self.form_id = uuid.uuid4().hex
        self.lock = threading.RLock()
        self.last_access = time.monotonic()
        self.loaded_at = ""
        self.loaded_path = ""
        self.loaded_settings: Optional[tuple] = None
        self.data: List[List[Optional[str]]] = []
        self.field_map: Optional[VbaDictionary] = None
        self.table: Optional[MasterTable] = None
        self.load_ok = False
        self.search_text = ""
        self.lb1: List[ListRow] = []
        self.lb2: List[ListRow] = []
        self.lb2_map: List[int] = []
        self.lb2_missing: List[str] = []
        self.lb1_index = -1
        self.lb2_index = -1
        self.captions: Dict[str, str] = {label: "" for _, label in DETAIL_ROWS}
        self.summary: Optional[Dict[str, str]] = None
        self.messages: List[UiMessage] = []
        self.warnings: List[str] = []
        self.last_detail_source: Optional[Dict[str, Any]] = None

    # ------------------------------------------------------------------ 開く
    def initialize(self, force: bool = False) -> None:
        self.log.info("[coilmaster] 画面を開く%s", "（最新に更新）" if force else "")
        try:
            self._load(force)
        except AccessReadError as exc:
            path = self.settings.db_path
            self.log.info("[LoadFromAccdb] エラー Err=%s / %s（段階=%s）", exc.number, exc.description, exc.stage)
            self.messages.append(UiMessage(
                "critical", "データを読み込めません",
                "包装仕様マスタ（%s）を読み込めませんでした。\n\n場所: %s\nテーブル: %s\n内容: %s%s\n\n"
                "ネットワークや共有フォルダーに接続できるか確認してください。場所が変わった場合は、"
                "マスタ整備画面の「包装仕様表示で使うデータの場所」で変更できます。"
                % (_label(self.settings), path, self.settings.table_name, exc.description,
                   "（Err=%s）" % exc.number if exc.number != -1 else "")))
            return
        except Exception as exc:  # 想定外の不具合も画面に案内を出す
            self.log.error("[coilmaster] 想定外エラー\n%s", traceback.format_exc())
            self.messages.append(UiMessage("critical", "データを読み込めません",
                                           "読み込み中に想定外のエラーが発生しました: %s\nログ（状態画面の「ログ」）を確認してください。" % exc))
            return
        self._build_lists()
        self.log.info("[coilmaster] 準備完了 LB1=%d LB2=%d", len(self.lb1), len(self.lb2))

    def _load(self, force: bool = False) -> None:
        db_path = self.settings.db_path
        self.log.info("[LoadFromAccdb] パス=%s", db_path)
        if hasattr(self.reader, "invalidate"):   # CachedReader（一時保存つき）
            table = self.reader.read_table(db_path, self.settings.table_name, force=force)
        else:
            table = self.reader.read_table(db_path, self.settings.table_name)
        self.table = table
        self.loaded_path = db_path
        self.loaded_settings = self.settings_key()
        self.loaded_at = table.loaded_at or time.strftime("%Y/%m/%d %H:%M:%S")
        for w in table.warnings:
            self.log.warning("[LoadFromAccdb] %s", w)
            self.warnings.append(w)
        fmap = VbaDictionary(self.engine)
        for fi, name in enumerate(table.field_names):
            fmap.set(name, fi)
        self.field_map = fmap
        self.log.info("[LoadFromAccdb] 行数=%d フィールド数=%d", len(table.rows), len(table.field_names))
        missing = [f for f in REQUIRED_FIELDS if not fmap.exists(f)]
        if missing:
            text = "包装仕様マスタに次の項目が見つかりません: %s\n該当する欄は空欄で表示します。" % "、".join(missing)
            self.messages.append(UiMessage("exclamation", "項目が見つかりません", text))
            self.warnings.append("項目なし: " + "、".join(missing))
        data = [list(r) for r in table.rows]
        nyu = self._col(F_NYU)
        if nyu is not None:
            data = stable_sort_rows(data, nyu, self.engine)
        self.data = data
        self.load_ok = True
        if not data:
            self.messages.append(UiMessage("information", "データが 0 件です",
                                           "包装仕様マスタ（%s）にデータがありません。" % self.settings.table_name))

    def _col(self, name: str) -> Optional[int]:
        """項目の列番号（無い項目は None。VBA のように自動追加はしない）。"""
        if self.field_map is None or not self.field_map.exists(name):
            return None
        return self.field_map.item(name)

    def _val(self, row: List[Optional[str]], name: str) -> str:
        c = self._col(name)
        return "" if c is None else cstr_nz(row[c])

    def _lb1_row(self, r: int) -> ListRow:
        row = self.data[r]
        return ListRow(r, [self._val(row, F_NYU), self._val(row, F_YOTO), self._val(row, F_KUBUN),
                           self.engine.trim(self._val(row, F_NO))])

    def _build_lists(self) -> None:
        self.lb1 = [self._lb1_row(r) for r in range(len(self.data))]
        self.lb2 = []
        self.lb2_map = []
        self.lb2_missing = []
        if self._col(F_NO) is None:
            return
        for raw in vb_split(self.settings.filter_nos, ","):
            target = self.engine.trim(raw)
            if target == "":
                continue
            for r, row in enumerate(self.data):
                no_val = self.engine.trim(self._val(row, F_NO))
                if self.engine.compare(no_val, target) == 0:
                    self.lb2.append(ListRow(r, [self._val(row, F_NYU), no_val]))
                    self.lb2_map.append(r)
                    break
            else:
                self.lb2_missing.append(target)
        if self.lb2_missing:
            self.log.info("[BuildListBox] データに無い指定№: %s", ",".join(self.lb2_missing))

    # ------------------------------------------------------------------ 検索
    def search_fields(self) -> List[str]:
        return list(getattr(self.settings, "search_fields", None) or [F_NYU])

    def filter_lb1(self, keyword: str) -> None:
        self.search_text = keyword
        kw = self.engine.trim(keyword)
        fields = [c for c in (self._col(f) for f in self.search_fields()) if c is not None]
        had_selection = self.lb1_index >= 0
        self.lb1_index = -1
        if had_selection:
            self.log.info("[OnListChange] LB1 ListIndex=-1（検索で選択解除）")
        rows = []
        for r, row in enumerate(self.data):
            if kw == "" or any(self.engine.instr(cstr_nz(row[c]), kw) > 0 for c in fields):
                rows.append(self._lb1_row(r))
        self.lb1 = rows
        self.log.info("[FilterLB1] kw=%s 件数=%d", kw, len(self.lb1))

    # ------------------------------------------------------------------ 選択
    def on_list_change(self, lb_id: str, list_index: int) -> bool:
        """一覧の選択変更。同じ行の再選択では何もしない。戻り値: 詳細を更新したか。"""
        if lb_id == "1":
            if list_index == self.lb1_index:
                return False
            if list_index >= len(self.lb1) or list_index < -1:
                raise VbaError(*ERR_SUBSCRIPT)
            self.lb1_index = list_index
            self.log.info("[OnListChange] LB1 ListIndex=%d", list_index)
            if list_index < 0:
                return False
            if getattr(self.settings, "lb1_index_mode", "selected_row") == "vba_raw_index":
                data_row = list_index  # VBA の不具合を再現（照合用）
            else:
                data_row = self.lb1[list_index].data_row
        elif lb_id == "2":
            if list_index == self.lb2_index:
                return False
            if list_index >= len(self.lb2) or list_index < -1:
                raise VbaError(*ERR_SUBSCRIPT)
            self.lb2_index = list_index
            self.log.info("[OnListChange] LB2 ListIndex=%d", list_index)
            if list_index < 0:
                return False
            data_row = self.lb2_map[list_index]
        else:
            return False
        if data_row >= len(self.data):
            return False
        self._apply_detail(data_row)
        self.last_detail_source = {"lb": lb_id, "list_index": list_index, "data_row": data_row}
        return True

    def detail_values(self, data_row: int) -> List[Tuple[str, str, str]]:
        """(フィールド名, ラベル ID, 表示値) の 14 行。"""
        row = self.data[data_row]
        out: List[Tuple[str, str, str]] = []
        for fld, label in DETAIL_ROWS:
            if fld == "__指導書":
                v1 = self._val(row, SHIDOSHO_1)
                v2 = self._val(row, SHIDOSHO_2)
                val = (v1 + " " + v2) if (v1 != "" and v2 != "") else (v1 + v2)
            else:
                val = self._val(row, fld)
            out.append((fld, label, val))
        return out

    def _apply_detail(self, data_row: int) -> None:
        for fld, label, val in self.detail_values(data_row):
            self.captions[label] = val
            self.log.info("  [%s]=%s", fld, val)
        row = self.data[data_row]
        self.summary = {"nyu": self._val(row, F_NYU), "yoto": self._val(row, F_YOTO),
                        "kubun": self._val(row, F_KUBUN), "no": self.engine.trim(self._val(row, F_NO))}

    # ------------------------------------------------------------------ 包装仕様書№
    def on_url_click(self) -> Tuple[str, str]:
        """(コピーする文字列, 開く URL)。№の前後の空白は除いてコピーする。"""
        txt = self.engine.trim(self.captions[URL_LBL])
        self.log.info("[OnLabel88Click] コピー値=%s", txt)
        return txt, self.settings.target_url

    def settings_key(self) -> tuple:
        """画面の内容に影響する設定（変わったら開き直しが必要）。"""
        s = self.settings
        return (s.db_path, s.table_name, s.filter_nos, getattr(s, "data_source", ""))

    # ------------------------------------------------------------------ 画面へ渡す状態
    def state(self, include_messages: bool = False) -> Dict[str, Any]:
        st: Dict[str, Any] = {
            "form_id": self.form_id,
            "caption": FORM_CAPTION,
            "load_ok": self.load_ok,
            "search_text": self.search_text,
            "search_fields": self.search_fields(),
            "lb1_headers": LB1_HEADERS,
            "lb2_headers": LB2_HEADERS,
            "lb1": [r.columns for r in self.lb1],
            "lb1_index": self.lb1_index,
            "lb2": [r.columns for r in self.lb2],
            "lb2_index": self.lb2_index,
            "lb2_missing": self.lb2_missing,
            "total": len(self.data),
            "captions": self.captions,
            "summary": self.summary,
            "layout": DETAIL_LAYOUT,
            "url_hint": URL_HINT,
            "target_url": self.settings.target_url,
        }
        if self.table is not None:
            st["data_info"] = {
                "source": self.table.source,
                "rows": len(self.table.rows),
                "fields": len(self.table.field_names),
                "read_ms": self.table.read_ms,
                "loaded_at": self.loaded_at,
                "warnings": self.warnings,
                "label": _label(self.settings),
                "journal_mode": self.table.extra.get("journal_mode", ""),
            }
        st["freshness_check_sec"] = getattr(self.settings, "freshness_check_sec", 0)
        if include_messages:
            st["messages"] = [m.to_json() for m in self.messages]
        return st


class FormStore:
    """開いている画面の保持。古いものから破棄する。"""

    def __init__(self, max_forms: int = 30, idle_sec: float = 12 * 3600):
        self.max_forms = max_forms
        self.idle_sec = idle_sec
        self._lock = threading.Lock()
        self._forms: "OrderedDict[str, CoilMasterForm]" = OrderedDict()

    def _expire(self) -> None:
        limit = time.monotonic() - self.idle_sec
        for fid in [k for k, f in self._forms.items() if f.last_access < limit]:
            self._forms.pop(fid, None)

    def add(self, form: CoilMasterForm) -> None:
        with self._lock:
            self._expire()
            self._forms[form.form_id] = form
            while len(self._forms) > self.max_forms:
                self._forms.popitem(last=False)

    def get(self, form_id: str) -> Optional[CoilMasterForm]:
        with self._lock:
            form = self._forms.get(form_id)
            if form is not None:
                self._forms.move_to_end(form_id)
                form.last_access = time.monotonic()
            return form

    def remove(self, form_id: str) -> bool:
        with self._lock:
            return self._forms.pop(form_id, None) is not None

    def count(self) -> int:
        with self._lock:
            return len(self._forms)
