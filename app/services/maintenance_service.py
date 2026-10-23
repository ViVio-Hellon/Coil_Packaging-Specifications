"""マスタ整備画面の状態管理（取込 → 実行 → 保存）。"""
from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..repositories import csv_repository
from .sheet_cleaning_service import (COL_12, COL_6, COL_93, COL_KEY, OperationResult, Worksheet,
                                     column_letter, delete_rows_with_multiple_conditions,
                                     super_clean_column93)
from .vba_compat import TextEngine

HIGHLIGHT_COLS = {COL_6: "6列目（判定）", COL_12: "12列目（コイル判定）", COL_KEY: "88列目（キー）",
                  COL_93: "93列目（整形対象）"}


class SheetSession:
    def __init__(self, name: str, encoding: str, rows: List[List[str]]):
        self.sheet_id = uuid.uuid4().hex
        self.name = name
        self.encoding = encoding
        self.original = [list(r) for r in rows]
        self.ws = Worksheet(rows)
        self.history: List[Dict[str, Any]] = []
        self.saved: List[str] = []
        self.lock = threading.Lock()
        self.created = time.time()

    def reset(self) -> None:
        self.ws = Worksheet(self.original)
        self.history.append({"op": "reset", "at": time.strftime("%H:%M:%S")})

    def info(self) -> Dict[str, Any]:
        return {
            "sheet_id": self.sheet_id,
            "name": self.name,
            "encoding": self.encoding,
            "encoding_label": csv_repository.ENCODING_LABELS.get(self.encoding, self.encoding),
            "rows": self.ws.max_row,
            "cols": self.ws.max_col,
            "original_rows": len(self.original),
            "history": self.history,
            "saved": self.saved,
        }

    def preview(self, offset: int, limit: int) -> Dict[str, Any]:
        width = max(self.ws.max_col, COL_93)
        start = max(1, offset + 1)
        end = min(self.ws.max_row, start + limit - 1)
        rows = []
        for r in range(start, end + 1):
            rows.append({"row": r, "cells": [self.ws.cell(r, c) for c in range(1, width + 1)]})
        return {
            "offset": start - 1,
            "limit": limit,
            "total": self.ws.max_row,
            "columns": [{"index": c, "letter": column_letter(c), "note": HIGHLIGHT_COLS.get(c, "")}
                        for c in range(1, width + 1)],
            "rows": rows,
        }


class MaintenanceService:
    def __init__(self, engine: TextEngine, output_dir: Path, preview_rows: int, max_upload_mb: int,
                 duplicate_compare: str, sessions_max: int, logger, duplicate_scope: str = "row",
                 narrow_mode: str = "intent"):
        self.duplicate_scope = duplicate_scope
        self.narrow_mode = narrow_mode
        self.engine = engine
        self.output_dir = output_dir
        self.preview_rows = preview_rows
        self.max_upload_bytes = max_upload_mb * 1024 * 1024
        self.duplicate_compare = duplicate_compare
        self.sessions_max = sessions_max
        self.log = logger
        self._lock = threading.Lock()
        self._sessions: "OrderedDict[str, SheetSession]" = OrderedDict()

    def load(self, name: str, data: bytes) -> SheetSession:
        if len(data) > self.max_upload_bytes:
            raise ValueError("ファイルが大きすぎます（上限 %d MB）" % (self.max_upload_bytes // 1024 // 1024))
        text, enc = csv_repository.decode_bytes(data)
        rows = csv_repository.parse_csv(text)
        session = SheetSession(name, enc, rows)
        with self._lock:
            self._sessions[session.sheet_id] = session
            while len(self._sessions) > self.sessions_max:
                self._sessions.popitem(last=False)
        self.log.info("[マスタ整備] 取込 %s 行=%d 列=%d 文字コード=%s", name, session.ws.max_row,
                      session.ws.max_col, enc)
        return session

    def get(self, sheet_id: str) -> Optional[SheetSession]:
        with self._lock:
            return self._sessions.get(sheet_id)

    def run(self, session: SheetSession, op: str) -> OperationResult:
        if op == "delete_rows":
            result = delete_rows_with_multiple_conditions(session.ws, self.engine, self.duplicate_compare,
                                                          self.duplicate_scope)
        elif op == "clean93":
            result = super_clean_column93(session.ws, self.engine, self.narrow_mode)
        else:
            raise ValueError("不明な処理です: %s" % op)
        d = result.details
        summary = {
            "op": op,
            "at": time.strftime("%H:%M:%S"),
            "message": result.message,
            "exited_early": result.exited_early,
            "deleted": len(d.get("deleted", [])),
            "duplicates": len(d.get("duplicates", [])),
            "changes": len(d.get("changes", [])),
        }
        session.history.append(summary)
        self.log.info("[マスタ整備] %s 実行 %s", op, summary)
        return result

    def save(self, session: SheetSession) -> Dict[str, Any]:
        path, enc, warnings = csv_repository.save_csv(session.ws.trimmed_rows(), self.output_dir,
                                                     session.name, session.encoding)
        session.saved.append(str(path))
        self.log.info("[マスタ整備] 保存 %s（%s）", path, enc)
        return {"path": str(path), "folder": str(path.parent), "encoding": enc,
                "encoding_label": csv_repository.ENCODING_LABELS.get(enc, enc), "warnings": warnings}
