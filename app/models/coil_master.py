"""コイル包装仕様マスタで扱うデータの形。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class MasterTable:
    """SELECT * FROM [コイル包装仕様マスタ] の結果（値は CStr 済み、Null は None）。"""

    field_names: List[str]
    field_types: List[int]
    rows: List[List[Optional[str]]]
    declared_count: int
    source: str
    loaded_at: str = ""
    read_ms: int = 0
    warnings: List[str] = field(default_factory=list)
    signature: Optional[tuple] = None          # 読込時点のファイルの状態（変更検知用）
    extra: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ListRow:
    """リストボックス 1 行。data_row は並べ替え後 mData の行番号。"""

    data_row: int
    columns: List[str]


@dataclass
class UiMessage:
    """MsgBox 相当。kind: critical / exclamation / information"""

    kind: str
    title: str
    text: str

    def to_json(self) -> Dict[str, Any]:
        return {"kind": self.kind, "title": self.title, "text": self.text}
