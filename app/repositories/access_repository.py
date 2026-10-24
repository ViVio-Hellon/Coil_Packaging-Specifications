"""Access（.accdb）読込。

Python に追加ライブラリを入れられないため、次の経路で読む:

    Python ─ subprocess ─ cscript.exe ─ VBScript ─ ADODB.Connection ─ ACE OLE DB ─ Access

VBScript（assets/vbs/read_access_table.vbs）は VBA の LoadFromAccdb と同じ
接続文字列・SQL（SELECT * FROM [表]）・カーソル（adOpenStatic, adLockReadOnly）を使い、
各値を CStr() した文字列で UTF-16 ファイルへ書き出す。
"""
from __future__ import annotations

import logging
import os
import subprocess
import time
import uuid
from pathlib import Path
from typing import List, Optional

from app_core.paths import APP_ROOT
from app_core.winapi import IS_WINDOWS, hidden_creationflags

from ..models.coil_master import MasterTable

VBS_PATH = APP_ROOT / "assets" / "vbs" / "read_access_table.vbs"
DUMP_MAGIC = "#COILMASTER-DUMP"

# ADO「プロバイダーが見つかりません」（32/64bit 不一致など）
PROVIDER_NOT_FOUND_NUMBERS = {3706, -2146824582}


class AccessReadError(Exception):
    """VBA の Err 相当（Number / Description / Source）を保持する。"""

    def __init__(self, stage: str, number: int, description: str, source: str = ""):
        super().__init__("%s: Err=%s / %s" % (stage, number, description))
        self.stage = stage
        self.number = number
        self.description = description
        self.source = source


def _unescape(token: str) -> str:
    if "\\" not in token:
        return token
    out: List[str] = []
    i = 0
    n = len(token)
    while i < n:
        ch = token[i]
        if ch == "\\" and i + 1 < n:
            nx = token[i + 1]
            out.append({"\\": "\\", "t": "\t", "r": "\r", "n": "\n", "0": "\x00"}.get(nx, "\\" + nx))
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def parse_dump(text: str, source: str) -> MasterTable:
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = text.split("\n")
    if not lines or not lines[0].startswith(DUMP_MAGIC):
        raise AccessReadError("PARSE", -1, "読込結果の形式が正しくありません", source)
    fields: Optional[List[str]] = None
    types: List[int] = []
    count = -1
    rows: List[List[Optional[str]]] = []
    warnings: List[str] = []
    ended = False
    for raw in lines[1:]:
        line = raw[:-1] if raw.endswith("\r") else raw
        if line.startswith("#ERROR\t"):
            parts = line.split("\t")
            parts += [""] * (6 - len(parts))
            try:
                number = int(parts[2])
            except ValueError:
                number = -1
            raise AccessReadError(parts[1], number, _unescape(parts[3]), _unescape(parts[4]))
        if line.startswith("#FIELDS"):
            fields = [_unescape(x) for x in line.split("\t")[1:]]
        elif line.startswith("#TYPES"):
            types = [int(x) for x in line.split("\t")[1:] if x.strip()]
        elif line.startswith("#COUNT"):
            try:
                count = int(line.split("\t")[1])
            except (IndexError, ValueError):
                count = -1
        elif line == "#END":
            ended = True
            break
        elif line.startswith("R\t") or line == "R":
            if fields is None:
                raise AccessReadError("PARSE", -1, "フィールド行より前にデータ行があります", source)
            parts = line.split("\t")[1:]
            if len(parts) != len(fields):
                raise AccessReadError("PARSE", -1, "列数が一致しません（%d 行目）" % (len(rows) + 1), source)
            row: List[Optional[str]] = []
            for fi, tok in enumerate(parts):
                if tok == "\\N" or tok == "\\E":
                    row.append(None)
                elif tok.startswith("\\X"):
                    # CStr できない値（添付ファイル型など）。VBA でも CStr 時にエラー/不定となる
                    row.append("")
                    msg = "文字列化できない値: フィールド[%s] 型=%s" % (fields[fi], _unescape(tok[2:]))
                    if msg not in warnings:
                        warnings.append(msg)
                else:
                    row.append(_unescape(tok))
            rows.append(row)
        elif line.strip() == "":
            continue
    if not ended:
        raise AccessReadError("READ", -1, "読込結果が途中で終わっています（処理が中断された可能性）", source)
    if fields is None:
        raise AccessReadError("PARSE", -1, "フィールド情報がありません", source)
    if count >= 0 and count != len(rows):
        warnings.append("RecordCount(%d) と読込件数(%d) が一致しません" % (count, len(rows)))
    return MasterTable(fields, types, rows, count, source, warnings=warnings)


class AccessTableReader:
    """cscript + VBScript で Access テーブルを読む。"""

    def __init__(self, work_dir: Path, cscript_paths: List[str], timeout_sec: int, provider: str,
                 logger: logging.Logger):
        self.work_dir = work_dir
        self.cscript_paths = cscript_paths
        self.timeout_sec = timeout_sec
        self.provider = provider
        self.log = logger

    def _candidates(self) -> List[str]:
        found = []
        for p in self.cscript_paths:
            expanded = os.path.expandvars(p)
            if os.path.isfile(expanded) and expanded not in found:
                found.append(expanded)
        return found

    def signature(self, db_path: str):
        from .sqlite_repository import signature_with_timeout
        return signature_with_timeout(db_path)

    def read_table(self, db_path: str, table: str) -> MasterTable:
        if not IS_WINDOWS:
            raise AccessReadError("CSCRIPT", -1, "Access 読込は Windows（cscript.exe）でのみ実行できます", "")
        candidates = self._candidates()
        if not candidates:
            raise AccessReadError("CSCRIPT", -1, "cscript.exe が見つかりません（設定 cscript.paths を確認）", "")
        last_error: Optional[AccessReadError] = None
        for exe in candidates:
            try:
                return self._read_with(exe, db_path, table)
            except AccessReadError as exc:
                last_error = exc
                if exc.number in PROVIDER_NOT_FOUND_NUMBERS or "provider" in exc.description.lower() \
                        or "プロバイダー" in exc.description:
                    self.log.info("[Access] %s でプロバイダー未登録。別のビット数の cscript で再試行します", exe)
                    continue
                raise
        assert last_error is not None
        raise last_error

    def _read_with(self, exe: str, db_path: str, table: str) -> MasterTable:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        out_path = self.work_dir / ("access_dump_%s.txt" % uuid.uuid4().hex)
        args = [exe, "//nologo", "//B", "//T:%d" % self.timeout_sec, str(VBS_PATH),
                db_path, table, str(out_path), self.provider]
        started = time.monotonic()
        try:
            proc = subprocess.run(args, capture_output=True, timeout=self.timeout_sec + 15,
                                  creationflags=hidden_creationflags())
            elapsed = int((time.monotonic() - started) * 1000)
            self.log.info("[Access] cscript=%s 終了コード=%s 所要=%dms", exe, proc.returncode, elapsed)
            if not out_path.exists():
                raise AccessReadError("CSCRIPT", proc.returncode,
                                      "VBScript が結果を出力しませんでした（終了コード %s）" % proc.returncode, exe)
            text = out_path.read_bytes().decode("utf-16", "surrogatepass")
            table_data = parse_dump(text, db_path)
            table_data.read_ms = elapsed
            return table_data
        except subprocess.TimeoutExpired:
            raise AccessReadError("CSCRIPT", -1, "Access 読込がタイムアウトしました（%d 秒）" % self.timeout_sec, exe)
        finally:
            try:
                out_path.unlink()
            except OSError:
                pass


class DumpFileReader:
    """同じ形式のテキストファイルから読む（開発・テスト・デモ用。本番では使わない）。"""

    def __init__(self, path: Path, logger: logging.Logger):
        self.path = path
        self.log = logger

    def signature(self, db_path: str):
        from .sqlite_repository import signature_with_timeout
        return signature_with_timeout(str(self.path))

    def read_table(self, db_path: str, table: str) -> MasterTable:
        if not self.path.is_file():
            raise AccessReadError("CONNECT", -2147467259, "ファイルが見つかりません: %s" % self.path, "DumpFileReader")
        raw = self.path.read_bytes()
        if raw.startswith(b"\xff\xfe"):
            text = raw.decode("utf-16")
        else:
            text = raw.decode("utf-8-sig")
        started = time.monotonic()
        data = parse_dump(text, str(self.path))
        data.read_ms = int((time.monotonic() - started) * 1000)
        return data


class CachedReader:
    """直近に読んだテーブルを使い回す（画面を開くたびに DB を読まないため）。

    * force=True（［最新に更新］）のときは必ず読み直す
    * 場所やテーブル名が変われば読み直す
    * 読込元がファイルの状態（signature）を返せる場合は、それが変わっていれば（他の PC が書き込んだ）
      保存期間内でも読み直す。古いデータを使い続けない
    * 日付が変わったら読み直す（前日に読んだデータを翌日に使わない）
    """

    def __init__(self, reader, ttl_sec: float, logger: logging.Logger, clock=time.monotonic,
                 today=lambda: time.strftime("%Y/%m/%d")):
        import threading

        self.reader = reader
        self.ttl_sec = ttl_sec
        self.log = logger
        self._clock = clock
        self._today = today
        self._lock = threading.Lock()
        self._key = None
        self._table: Optional[MasterTable] = None
        self._at = 0.0
        self._day = ""
        self.last_hit = False      # 直前の read_table が一時保存を使ったか（記録用）

    def invalidate(self) -> None:
        with self._lock:
            self._table = None

    def signature(self, db_path: str):
        fn = getattr(self.reader, "signature", None)
        return fn(db_path) if fn else None

    def is_changed(self, db_path: str, signature) -> Optional[bool]:
        """読込時点から DB ファイルが変わったか。分からなければ None。"""
        if signature is None:
            return None
        now = self.signature(db_path)
        if now is None:
            return None
        return now != signature

    def read_table(self, db_path: str, table: str, force: bool = False) -> MasterTable:
        key = (db_path, table)
        with self._lock:
            cached = self._table if self._key == key else None
            at, day = self._at, self._day
        if cached is not None and not force and self.ttl_sec > 0 and self._clock() - at < self.ttl_sec:
            reason = ""
            if day != self._today():
                reason = "日付が変わったため"
            elif cached.signature is not None:
                now = self.signature(db_path)
                if now is not None and now != cached.signature:
                    reason = "他の PC でマスタが更新されたため"
            if not reason:
                self.log.info("[LoadFromAccdb] 一時保存のデータを使用（%s 読込分）", cached.loaded_at)
                self.last_hit = True
                return cached
            self.log.info("[LoadFromAccdb] %s読み直します", reason)
        self.last_hit = False
        sig = self.signature(db_path)      # 読む前に取る（読込中に書き込まれても次回に検知できる）
        data = self.reader.read_table(db_path, table)
        if data.signature is None:
            data.signature = sig
        if not data.loaded_at:
            data.loaded_at = time.strftime("%Y/%m/%d %H:%M:%S")
        with self._lock:
            self._key = key
            self._table = data
            self._at = self._clock()
            self._day = self._today()
        return data
