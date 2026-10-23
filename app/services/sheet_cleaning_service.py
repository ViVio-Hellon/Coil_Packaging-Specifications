"""マスタ整備（modCoilMaster の DeleteRowsWithMultipleConditions / SuperCleanColumn93）。

既定では VBA の不便な点を改善している（設定で VBA と同じ動きにも戻せる）。
  * 重複削除: VBA（Excel の RemoveDuplicates）は 1～88 列だけを詰めるため 89 列目以降が
    別の行に残ってずれる → 既定は重複行を丸ごと削除（duplicate_scope="row"）
  * 93 列目の整形: VBA の StrConv(vbNarrow) はカタカナまで半角にし、「、」も半角「､」に
    なって日付区切りとして使われない → 既定は英数・記号・空白だけ半角（narrow_mode="intent"）。
    VBA のコメント「全角を半角にする（英数・スペース・記号が半角に統一される）」の意図どおり

VBA は ActiveSheet のセルを直接書き換える。Web 版ではシートを
「行 × 列の文字列表」（Worksheet）として持ち、Excel の動作を再現する。

再現している Excel の動作
* Cells(Rows.Count, 列).End(xlUp).Row … その列で最後に値がある行。無ければ 1。
* Rows(i).Delete … 行全体を削除し、下の行が上へ詰まる。
* Range(A1:CJn).RemoveDuplicates Columns:=88, Header:=xlYes
    … 範囲（1～88 列）の中だけで重複行を削除し上へ詰める。
      範囲外（89 列目以降）は動かない（Excel の仕様どおり）。
      大文字・小文字は区別しない。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence

from .vba_compat import TextEngine, narrow_alnum

COL_KEY = 88      # 包装仕様書№（推定）
COL_6 = 6
COL_12 = 12
COL_93 = 93       # 修正履歴（推定）
VAL_STARS = "****"
VAL_COIL = "コイル"
MSG_DELETE_DONE = "全ての条件（空白・****・コイル以外・重複）の処理が完了しました。"
MSG_CLEAN_DONE = "93列目の複雑なパターンをすべて整理しました！"

# SuperCleanColumn93 の正規表現（VBScript.RegExp、Global=True、MultiLine=False）
# VBScript の \d は [0-9]、\s は [ \f\n\r\t\v] のため re.ASCII を指定する
PAT_A = re.compile(r"^(\d{4})(\d{2})(\d{2})", re.ASCII)
PAT_B = re.compile(r"^(\d{4})[ ．,.\/、]+(\d{1,2})[ ．,.\/、]+(\d{1,2})", re.ASCII)
PAT_C = re.compile(r"^(\d{4})\s+(\d{1,2}/)", re.ASCII)


def column_letter(col: int) -> str:
    s = ""
    while col > 0:
        col, rem = divmod(col - 1, 26)
        s = chr(65 + rem) + s
    return s


class Worksheet:
    """1 始まりの行・列でアクセスするシート。空セルは ""。"""

    def __init__(self, rows: Sequence[Sequence[str]]):
        self.rows: List[List[str]] = [list(r) for r in rows]

    @property
    def max_row(self) -> int:
        return len(self.rows)

    @property
    def max_col(self) -> int:
        return max((len(r) for r in self.rows), default=0)

    def cell(self, r: int, c: int) -> str:
        if r < 1 or r > len(self.rows):
            return ""
        row = self.rows[r - 1]
        return row[c - 1] if c <= len(row) else ""

    def set_cell(self, r: int, c: int, value: str) -> None:
        while len(self.rows) < r:
            self.rows.append([])
        row = self.rows[r - 1]
        if len(row) < c:
            if value == "":
                return
            row.extend([""] * (c - len(row)))
        row[c - 1] = value

    def last_row_in_column(self, c: int) -> int:
        """Cells(Rows.Count, c).End(xlUp).Row"""
        for r in range(len(self.rows), 0, -1):
            if self.cell(r, c) != "":
                return r
        return 1

    def delete_row(self, r: int) -> None:
        if 1 <= r <= len(self.rows):
            del self.rows[r - 1]

    def remove_duplicates(self, last_row: int, last_col: int, key_col: int,
                          key_func: Callable[[str], str]) -> List[int]:
        """Range(Cells(1,1), Cells(last_row,last_col)).RemoveDuplicates key_col, Header:=xlYes

        戻り値: 削除した（元の）行番号。
        """
        keep: List[List[str]] = []
        removed: List[int] = []
        seen = set()
        for r in range(2, last_row + 1):
            key = key_func(self.cell(r, key_col))
            if key in seen:
                removed.append(r)
                continue
            seen.add(key)
            keep.append([self.cell(r, c) for c in range(1, last_col + 1)])
        if not removed:
            return removed
        for idx, r in enumerate(range(2, last_row + 1)):
            values = keep[idx] if idx < len(keep) else [""] * last_col
            for c in range(1, last_col + 1):
                self.set_cell(r, c, values[c - 1])
        return removed

    def remove_duplicate_rows(self, last_row: int, key_col: int, key_func: Callable[[str], str]) -> List[int]:
        """2～last_row 行で key_col の重複を行ごと削除（最初の行を残す）。戻り値: 削除した元の行番号。"""
        seen = set()
        removed: List[int] = []
        for r in range(2, last_row + 1):
            key = key_func(self.cell(r, key_col))
            if key in seen:
                removed.append(r)
            else:
                seen.add(key)
        for r in reversed(removed):
            self.delete_row(r)
        return removed

    def trimmed_rows(self) -> List[List[str]]:
        """出力用: 末尾の空行・各行末尾の空セルを除いた表。"""
        rows = [list(r) for r in self.rows]
        for r in rows:
            while r and r[-1] == "":
                r.pop()
        while rows and not rows[-1]:
            rows.pop()
        return rows


@dataclass
class OperationResult:
    name: str
    message: Optional[str]                 # VBA の MsgBox 文言。途中終了（Exit Sub）時は None
    exited_early: bool = False
    details: Dict[str, Any] = field(default_factory=dict)


def _dup_key_func(mode: str) -> Callable[[str], str]:
    if mode == "exact":
        return lambda s: s
    return lambda s: s.lower()


def delete_rows_with_multiple_conditions(ws: Worksheet, engine: TextEngine,
                                         duplicate_compare: str = "ignore_case",
                                         duplicate_scope: str = "row") -> OperationResult:
    """DeleteRowsWithMultipleConditions"""
    last_row = ws.last_row_in_column(COL_KEY)
    if last_row < 2:
        return OperationResult("delete_rows", None, exited_early=True,
                               details={"last_row": last_row, "deleted": [], "duplicates": []})
    deleted: List[Dict[str, Any]] = []
    # 1. 下から順に条件削除
    for i in range(last_row, 1, -1):
        val88 = engine.trim(ws.cell(i, COL_KEY))
        val6 = engine.trim(ws.cell(i, COL_6))
        val12 = engine.trim(ws.cell(i, COL_12))
        reasons = []
        if val88 == "":
            reasons.append("88列目が空白")
        if val88 == VAL_STARS:
            reasons.append("88列目が****")
        if val6 == "":
            reasons.append("6列目が空白")
        if val12 != VAL_COIL:
            reasons.append("12列目がコイル以外")
        if reasons:
            deleted.append({"row": i, "key": ws.cell(i, COL_KEY), "reasons": reasons})
            ws.delete_row(i)
    # 2. 88 列目の重複削除（A～88 列の範囲内のみ）
    last_row2 = ws.last_row_in_column(COL_KEY)
    duplicates: List[int] = []
    if last_row2 >= 2:
        if duplicate_scope == "excel_range":
            duplicates = ws.remove_duplicates(last_row2, COL_KEY, COL_KEY, _dup_key_func(duplicate_compare))
        else:
            duplicates = ws.remove_duplicate_rows(last_row2, COL_KEY, _dup_key_func(duplicate_compare))
    deleted.reverse()
    return OperationResult("delete_rows", MSG_DELETE_DONE, details={
        "last_row": last_row,
        "deleted": deleted,
        "last_row_after_delete": last_row2,
        "duplicates": duplicates,
        "duplicate_scope": duplicate_scope,
        "range_note": ("重複行は行ごと削除しました" if duplicate_scope == "row" else
                       "重複削除は 1～88 列の範囲内だけで行われ、89 列目以降は移動しません（Excel と同じ）"),
    })


def clean_revision_text(txt: str, engine: TextEngine, narrow_mode: str = "intent") -> str:
    """SuperCleanColumn93 の 1 セル分の変換。"""
    # 1. 全角→半角（intent: 英数・記号・空白だけ／vba: StrConv vbNarrow と同じ）
    txt = narrow_alnum(txt) if narrow_mode == "intent" else engine.strconv_narrow(txt)
    # 2-A. 8桁連続数字 → yyyy/mm/dd
    if PAT_A.search(txt):
        txt = PAT_A.sub(r"\1/\2/\3", txt)
    # 2-B. 先頭の日付区切りを / に
    m = PAT_B.search(txt)
    if m:
        clean_date = m.group(1) + "/" + m.group(2) + "/" + m.group(3)
        txt = PAT_B.sub(lambda _m: clean_date, txt)
    # 2-C. 「2021 8/13」→「2021/8/13」（Test せず常に Replace）
    txt = PAT_C.sub(r"\1/\2", txt)
    # 2-D. 余分な空白の整理（VBA Replace：左から重ならずに全置換）
    txt = txt.replace(" /", "/")
    txt = txt.replace("/ ", "/")
    return txt


def super_clean_column93(ws: Worksheet, engine: TextEngine, narrow_mode: str = "intent") -> OperationResult:
    """SuperCleanColumn93"""
    last_row = ws.last_row_in_column(COL_93)
    if last_row < 2:
        return OperationResult("clean93", None, exited_early=True, details={"last_row": last_row, "changes": []})
    changes: List[Dict[str, Any]] = []
    for i in range(2, last_row + 1):
        txt = ws.cell(i, COL_93)
        if txt != "":
            new = clean_revision_text(txt, engine, narrow_mode)
            ws.set_cell(i, COL_93, new)
            if new != txt:
                changes.append({"row": i, "before": txt, "after": new})
    return OperationResult("clean93", MSG_CLEAN_DONE, details={"last_row": last_row, "changes": changes})
