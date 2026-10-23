"""coilmaster（コイル包装仕様マスタ）の業務ロジック。

VBA UserForm の各プロシージャを、画面に依存しない形へ移したもの。
1 インスタンス = 1 フォーム（ブラウザーの 1 画面）。

| VBA                          | Python                          |
|------------------------------|---------------------------------|
| UserForm_Initialize          | CoilMasterForm.initialize       |
| LoadFromAccdb                | _load_from_accdb                |
| BuildListBox                 | _build_list_box                 |
| BuildDetailLabels            | _build_detail_labels            |
| FilterLB1（clsTxEvents）      | filter_lb1                      |
| OnListChange（clsLbEvents）   | on_list_change                  |
| OnLabel88Click（clsLblClick） | on_url_click                    |
| ShowUrlHint（clsLblHover）    | 画面（CSS ツールチップ）           |
| DebugLog                     | logging（app.log）               |

エラーの扱いも VBA と同じ流れにする:
  LoadFromAccdb / BuildListBox / BuildDetailLabels のエラー
    → Initialize の ErrHandler → MsgBox "Err=番号 / 説明"（タイトル: coilmaster 初期化エラー）
  イベント処理中の未処理エラー → 実行時エラー表示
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
from .vba_compat import TextEngine, VbaDictionary, col_index, cstr_nz, stable_sort_rows, vb_split

FORM_CAPTION = "コイル包装仕様マスタ"
LB_F1 = "納入先名"
LB_F2 = "用途名"
LB_F3 = "外装形態区分名"
URL_FIELD = "包装仕様書№"
LBL_PFX = "lbl_v_"
URL_LBL = "lbl_v_url"
INIT_ERROR_TITLE = "coilmaster 初期化エラー"
MSGBOX_DEFAULT_TITLE = "Microsoft Excel"   # タイトル省略時の MsgBox
LB1_MISSING_TEXT = "LB1フィールドが見つかりません: %s/%s/%s" % (LB_F1, LB_F2, LB_F3)
URL_HINT = "クリックでコピー＆URL開く"
SEARCH_LABEL = "納入先 検索"
LB1_HEADERS = [LB_F1, LB_F2, LB_F3]
LB2_HEADERS = ["納入先名", "包装仕様書№"]
SHIDOSHO_1 = "指導書ﾒｯｾｰｼﾞ1"
SHIDOSHO_2 = "指導書ﾒｯｾｰｼﾞ2"

# OnListChange の rows(13, 1) 表（フィールド名, ラベル名）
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
    (URL_FIELD, URL_LBL),
    ("修正履歴", LBL_PFX + "11"),
    ("作成日付", LBL_PFX + "12"),
    ("更新日付", LBL_PFX + "13"),
]

# BuildDetailLabels の配置（セクション見出し・キー表示名・ラベル名）
DETAIL_LAYOUT: List[Dict[str, Any]] = [
    {"section": "指導書", "width": "full", "rows": [
        {"key": "指導書ﾒｯｾｰｼﾞ", "label": LBL_PFX + "0"}]},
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
        {"key": "包装仕様書№", "label": URL_LBL, "url": True},
        {"key": "修正履歴", "label": LBL_PFX + "11"},
        {"key": "作成日付", "label": LBL_PFX + "12"},
        {"key": "更新日付", "label": LBL_PFX + "13"}]},
]

ERR_TYPE_MISMATCH = (13, "型が一致しません。")
ERR_SUBSCRIPT = (9, "インデックスが有効範囲にありません。")
ERR_OBJECT_NOT_SET = (91, "オブジェクト変数または With ブロック変数が設定されていません。")
ERR_CONTROL_NOT_FOUND = (-2147024809, "指定されたオブジェクトが見つかりませんでした。")


class VbaError(Exception):
    """VBA の Err（Number / Description）に相当する業務エラー。"""

    def __init__(self, number: int, description: str):
        super().__init__("Err=%s / %s" % (number, description))
        self.number = number
        self.description = description


class CoilMasterForm:
    """1 画面分の状態（VBA の mData / mFieldMap / mLb / mLb2 / mLb2Map / ラベル Caption）。"""

    def __init__(self, settings, reader, engine: TextEngine, logger: logging.Logger):
        self.settings = settings
        self.reader = reader
        self.engine = engine
        self.log = logger
        self.form_id = uuid.uuid4().hex
        self.lock = threading.RLock()
        self.last_access = time.monotonic()
        # mData（None = 未割当の Variant / Empty）
        self.data: Optional[List[List[Optional[str]]]] = None
        self.field_map: Optional[VbaDictionary] = None
        self.table: Optional[MasterTable] = None
        # コントロール（None = 未作成）
        self.search_text: Optional[str] = None
        self.lb1: Optional[List[ListRow]] = None
        self.lb2: Optional[List[ListRow]] = None
        self.lb2_map: List[int] = []
        self.lb1_index = -1
        self.lb2_index = -1
        self.captions: Optional[Dict[str, str]] = None
        self.messages: List[UiMessage] = []
        self.last_detail_source: Optional[Dict[str, Any]] = None

    # ------------------------------------------------------------------ Initialize
    def initialize(self) -> None:
        self.log.info("[coilmaster] Initialize 開始")
        try:
            self._load_from_accdb()
            self._build_list_box()
            self._build_detail_labels()
            self.log.info("[coilmaster] Initialize 完了")
        except VbaError as exc:
            msg = "Err=%s / %s" % (exc.number, exc.description)
            self.log.info("[coilmaster] エラー %s", msg)
            self.messages.append(UiMessage("critical", INIT_ERROR_TITLE, msg))
        except Exception as exc:  # Python 側の想定外エラーも同じ画面表示へ寄せる
            self.log.error("[coilmaster] 想定外エラー\n%s", traceback.format_exc())
            msg = "Err=PY / %s: %s" % (type(exc).__name__, exc)
            self.messages.append(UiMessage("critical", INIT_ERROR_TITLE, msg))

    def _load_from_accdb(self) -> None:
        db_path = self.settings.db_path
        self.log.info("[LoadFromAccdb] パス=%s", db_path)
        try:
            table = self.reader.read_table(db_path, self.settings.table_name)
        except AccessReadError as exc:
            self.log.info("[LoadFromAccdb] エラー Err=%s / %s（段階=%s）", exc.number, exc.description, exc.stage)
            raise VbaError(exc.number, exc.description)
        self.table = table
        for w in table.warnings:
            self.log.warning("[LoadFromAccdb] %s", w)
        fmap = VbaDictionary(self.engine)
        for fi, name in enumerate(table.field_names):
            fmap.set(name, fi)
        self.field_map = fmap
        row_count = len(table.rows)
        self.log.info("[LoadFromAccdb] 行数=%d フィールド数=%d", row_count, len(table.field_names))
        if row_count == 0:
            return  # VBA: rs.Close: cn.Close: Exit Sub（mData は未割当のまま）
        data = [list(r) for r in table.rows]
        if fmap.exists(LB_F1):
            sort_col = col_index(fmap.item(LB_F1))
            data = stable_sort_rows(data, sort_col, self.engine)
            self.log.info("[LoadFromAccdb] 納入先名ソート完了")
        self.data = data
        self.log.info("[LoadFromAccdb] 完了")

    def _field_exists(self, name: str) -> bool:
        if self.field_map is None:
            return False
        return self.field_map.exists(name)

    def _require_data(self) -> List[List[Optional[str]]]:
        # VBA: UBound(mData, 1) を未割当の Variant に行うと「型が一致しません」
        if self.data is None:
            raise VbaError(*ERR_TYPE_MISMATCH)
        return self.data

    def _build_list_box(self) -> None:
        # 検索ボックス・LB1 ヘッダ・LB1 本体はデータ流し込み前に作成される
        self.search_text = ""
        self.lb1 = []
        if not (self._field_exists(LB_F1) and self._field_exists(LB_F2) and self._field_exists(LB_F3)):
            self.messages.append(UiMessage("exclamation", MSGBOX_DEFAULT_TITLE, LB1_MISSING_TEXT))
            return  # VBA: Exit Sub（LB2 は作成されない）
        assert self.field_map is not None
        c1 = col_index(self.field_map.item(LB_F1))
        c2 = col_index(self.field_map.item(LB_F2))
        c3 = col_index(self.field_map.item(LB_F3))
        data = self._require_data()
        for r, row in enumerate(data):
            self.lb1.append(ListRow(r, [cstr_nz(row[c1]), cstr_nz(row[c2]), cstr_nz(row[c3])]))

        # --- LB2（指定順・重複あり） ---
        self.lb2 = []
        c_nyu = col_index(self.field_map.item(LB_F1))
        # 包装仕様書№ が無い場合 Dictionary が Empty で自動追加 → 列 0 を参照（VBA と同じ）
        c_no = col_index(self.field_map.item(URL_FIELD))
        nos = vb_split(self.settings.filter_nos, ",")
        if not nos:
            raise VbaError(*ERR_SUBSCRIPT)  # VBA: ReDim mLb2Map(-1)
        self.lb2_map = []
        for raw in nos:
            target = self.engine.trim(raw)
            if target == "":
                continue
            for r, row in enumerate(data):
                no_val = self.engine.trim(cstr_nz(row[c_no]))
                if self.engine.compare(no_val, target) == 0:
                    self.lb2.append(ListRow(r, [cstr_nz(row[c_nyu]), no_val]))
                    self.lb2_map.append(r)
                    break
        self.log.info("[BuildListBox] LB1=%d LB2=%d", len(self.lb1), len(self.lb2))

    def _build_detail_labels(self) -> None:
        self.captions = {label: "" for _, label in DETAIL_ROWS}
        self.log.info("[BuildDetailLabels] 完了")

    # ------------------------------------------------------------------ FilterLB1
    def filter_lb1(self, keyword: str) -> None:
        """検索ボックスの Change → FilterLB1。"""
        if self.field_map is None:
            raise VbaError(*ERR_OBJECT_NOT_SET)
        if self.lb1 is None or self.search_text is None:
            return  # 検索ボックス自体が無い
        self.search_text = keyword
        fmap = self.field_map
        c1 = col_index(fmap.item(LB_F1))
        c2 = col_index(fmap.item(LB_F2))
        c3 = col_index(fmap.item(LB_F3))
        kw = keyword
        # mLb.Clear（選択中なら Change イベント → OnListChange が ListIndex=-1 で抜ける）
        had_selection = self.lb1_index >= 0
        self.lb1 = []
        self.lb1_index = -1
        if had_selection:
            self.log.info("[OnListChange] LB1 ListIndex=-1")
        data = self._require_data()
        for r, row in enumerate(data):
            nyu = cstr_nz(row[c1])
            if kw == "" or self.engine.instr(nyu, kw) > 0:
                self.lb1.append(ListRow(r, [nyu, cstr_nz(row[c2]), cstr_nz(row[c3])]))
        self.log.info("[FilterLB1] kw=%s 件数=%d", kw, len(self.lb1))

    # ------------------------------------------------------------------ OnListChange
    def on_list_change(self, lb_id: str, list_index: int) -> bool:
        """リスト選択の変更。戻り値: 詳細表示を更新したか。

        MSForms の Change は ListIndex が変わったときだけ発生するため、
        同じ行を再クリックした場合は何もしない。
        """
        if lb_id == "1":
            if self.lb1 is None:
                return False
            if list_index == self.lb1_index:
                return False
            if list_index >= len(self.lb1) or list_index < -1:
                raise VbaError(*ERR_SUBSCRIPT)
            self.lb1_index = list_index
            self.log.info("[OnListChange] LB1 ListIndex=%d", list_index)
            if list_index < 0:
                return False
            if self.settings.lb1_index_mode == "vba_raw_index":
                data_row = list_index  # VBA: 「LB1はmDataと1:1」前提（絞込後もそのまま）
            else:
                data_row = self.lb1[list_index].data_row
        elif lb_id == "2":
            if self.lb2 is None:
                return False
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

        if self.data is None:  # IsArrayAllocated
            return False
        if self.captions is None:
            raise VbaError(*ERR_CONTROL_NOT_FOUND)  # Me.Controls("lbl_v_0") が無い
        self._apply_detail(data_row)
        self.last_detail_source = {"lb": lb_id, "list_index": list_index, "data_row": data_row}
        return True

    def detail_values(self, data_row: int) -> List[Tuple[str, str, str]]:
        """(フィールド名, ラベル名, 表示値) の 14 行。"""
        assert self.data is not None and self.field_map is not None
        row = self.data[data_row]
        fmap = self.field_map
        out: List[Tuple[str, str, str]] = []
        for fld, label in DETAIL_ROWS:
            val = ""
            if fld == "__指導書":
                v1 = ""
                v2 = ""
                if fmap.exists(SHIDOSHO_1):
                    v1 = cstr_nz(row[col_index(fmap.item(SHIDOSHO_1))])
                if fmap.exists(SHIDOSHO_2):
                    v2 = cstr_nz(row[col_index(fmap.item(SHIDOSHO_2))])
                val = (v1 + " " + v2) if (v1 != "" and v2 != "") else (v1 + v2)
            elif fmap.exists(fld):
                val = cstr_nz(row[col_index(fmap.item(fld))])
            out.append((fld, label, val))
        return out

    def _apply_detail(self, data_row: int) -> None:
        assert self.captions is not None
        for fld, label, val in self.detail_values(data_row):
            self.captions[label] = val
            self.log.info("  [%s]=%s", fld, val)

    # ------------------------------------------------------------------ OnLabel88Click
    def on_url_click(self) -> Tuple[str, str]:
        """包装仕様書№ラベルのクリック: (コピーする文字列, 開く URL)。"""
        if self.captions is None:
            raise VbaError(*ERR_CONTROL_NOT_FOUND)
        txt = self.captions[URL_LBL]
        self.log.info("[OnLabel88Click] コピー値=%s", txt)
        return txt, self.settings.target_url

    # ------------------------------------------------------------------ 画面へ渡す状態
    def state(self, include_messages: bool = False) -> Dict[str, Any]:
        st: Dict[str, Any] = {
            "form_id": self.form_id,
            "caption": FORM_CAPTION,
            "built": {
                "search": self.search_text is not None,
                "lb1": self.lb1 is not None,
                "lb2": self.lb2 is not None,
                "details": self.captions is not None,
            },
            "search_label": SEARCH_LABEL,
            "search_text": self.search_text or "",
            "lb1_headers": LB1_HEADERS,
            "lb2_headers": LB2_HEADERS,
            "lb1": [r.columns for r in (self.lb1 or [])],
            "lb1_index": self.lb1_index,
            "lb2": [r.columns for r in (self.lb2 or [])],
            "lb2_index": self.lb2_index,
            "captions": self.captions,
            "layout": DETAIL_LAYOUT,
            "url_hint": URL_HINT,
            "target_url": self.settings.target_url,
            "lb1_index_mode": self.settings.lb1_index_mode,
        }
        if self.table is not None:
            st["data_info"] = {
                "source": self.table.source,
                "rows": len(self.table.rows),
                "fields": len(self.table.field_names),
                "read_ms": self.table.read_ms,
                "warnings": self.table.warnings,
            }
        if include_messages:
            st["messages"] = [m.to_json() for m in self.messages]
        return st


class FormStore:
    """開いている画面（フォーム）の保持。古いものから破棄する。"""

    def __init__(self, max_forms: int = 30):
        self.max_forms = max_forms
        self._lock = threading.Lock()
        self._forms: "OrderedDict[str, CoilMasterForm]" = OrderedDict()

    def add(self, form: CoilMasterForm) -> None:
        with self._lock:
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
