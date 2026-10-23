"""SQLite（.sqlite3）読込。

梱包資材マスタ（SQLite）は、他のツールが複数 PC から書き込む共有ファイルである。
このアプリは **読むだけ** で、次の方針で安全に読む。

* 読み取り専用で開く（URI の mode=ro と PRAGMA query_only）。ジャーナルやテーブルを作らない
* 接続は読むたびに開いて、読み終えたらすぐ閉じる（接続・ロック・ファイルハンドルを持ち続けない）
* 1 回の読込は 1 つの読み取りトランザクション（BEGIN〜COMMIT）。途中で他 PC が書き込んでも、
  読んでいる間の内容は一貫している（書き込み側はこちらが読み終わるまで待つ）
* 他 PC の書き込み中で「database is locked / busy」のときは、busy_timeout で待ち、
  それでも駄目なら間隔を空けて数回やり直す。最後まで駄目なら分かりやすい案内を出す
* ファイルの更新時刻・大きさ（signature）で変更を検知し、一時保存のデータを古いまま使わない
"""
from __future__ import annotations

import logging
import os
import re
import sqlite3
import threading
import time
from typing import List, Optional, Tuple
from urllib.parse import quote

from ..models.coil_master import MasterTable
from .access_repository import AccessReadError

DataReadError = AccessReadError   # 読込エラー（段階・番号・説明）。Access と共通

_ISO_DT = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?)?$")
_DATE_NAME = re.compile(r"(日付|日時|年月日)$")


def run_with_timeout(fn, timeout: float = 3.0):
    """共有フォルダーが応答しないときに待ち続けないよう、別スレッドで時間を区切って実行する。

    戻り値: (終わったか, 結果)。"""
    result = {}

    def run() -> None:
        try:
            result["v"] = fn()
        except Exception as exc:  # 呼び出し元で扱う
            result["e"] = exc

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        return False, None
    if "e" in result:
        raise result["e"]
    return True, result.get("v")


def sqlite_uri(path: str) -> str:
    """読み取り専用で開く URI。UNC（\\\\server\\share）と日本語・記号を含むパスに対応。

    pathlib の as_uri() は UNC を file://server/... にするが、SQLite はホスト名付き URI を
    受け付けないため、file:////server/share/... の形にする。"""
    p = os.path.abspath(path).replace("\\", "/")
    if not p.startswith("/"):
        p = "/" + p                       # C:/... → /C:/...
    return "file://" + quote(p, safe="/:") + "?mode=ro"     # UNC は file:////server/share/...


_HEADER = b"SQLite format 3\x00"


def file_signature(path: str) -> Optional[Tuple[int, ...]]:
    """変更検知用。本体の更新時刻・大きさ・SQLite の変更カウンター（先頭 24 バイト目）、
    -wal があればその更新時刻・大きさ。読めなければ None。"""
    try:
        st = os.stat(path)
    except OSError:
        return None
    counter = -1
    try:
        with open(path, "rb") as fp:
            head = fp.read(100)
        if head.startswith(_HEADER) and len(head) >= 28:
            counter = int.from_bytes(head[24:28], "big")   # コミットのたびに増える（rollback journal 方式）
    except OSError:
        pass
    wal = (0, 0)
    try:
        sw = os.stat(path + "-wal")
        wal = (sw.st_mtime_ns, sw.st_size)
    except OSError:
        pass
    return (st.st_mtime_ns, st.st_size, counter) + wal


def signature_with_timeout(path: str, timeout: float = 3.0) -> Optional[Tuple[int, ...]]:
    try:
        done, sig = run_with_timeout(lambda: file_signature(path), timeout)
    except Exception:
        return None
    return sig if done else None


def to_text(value, is_date: bool) -> Tuple[Optional[str], bool]:
    """SQLite の値を表示用文字列へ（VBA の CStr に近い形）。戻り値: (文字列, 変換できたか)。"""
    if value is None:
        return None, True
    if isinstance(value, str):
        if is_date:
            m = _ISO_DT.match(value)
            if m:
                y, mo, d, hh, mi, ss = m.groups()
                text = "%s/%s/%s" % (y, mo, d)
                if hh is not None and (hh, mi, ss or "00") != ("00", "00", "00"):
                    text += " %d:%s:%s" % (int(hh), mi, ss or "00")
                return text, True
        return value, True
    if isinstance(value, bool):
        return ("True" if value else "False"), True
    if isinstance(value, int):
        return str(value), True
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e15:
            return str(int(value)), True
        return repr(value), True
    return "", False   # BLOB など


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _is_busy(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


class SqliteTableReader:
    def __init__(self, timeout_sec: float, retries: int, logger: logging.Logger, retry_wait_sec: float = 1.0):
        self.timeout_sec = timeout_sec
        self.retries = retries
        self.retry_wait_sec = retry_wait_sec
        self.log = logger

    def source_path(self, db_path: str) -> str:
        return db_path

    def signature(self, db_path: str):
        return signature_with_timeout(db_path)

    def read_table(self, db_path: str, table: str) -> MasterTable:
        done, exists = run_with_timeout(lambda: os.path.isfile(db_path))
        if not done:
            raise DataReadError("CONNECT", -1, "フォルダーが応答しません（ネットワーク・共有フォルダーを確認してください）",
                                "sqlite")
        if not exists:
            raise DataReadError("CONNECT", -1, "ファイルが見つかりません（またはフォルダーにアクセスできません）", "sqlite")
        uri = sqlite_uri(db_path)
        started = time.monotonic()
        last: Optional[Exception] = None
        for attempt in range(self.retries + 1):
            try:
                names, rows, decl, journal = self._read_once(uri, table)
                break
            except sqlite3.OperationalError as exc:
                last = exc
                if _is_busy(exc) and attempt < self.retries:
                    wait = self.retry_wait_sec * (attempt + 1)
                    self.log.info("[SQLite] 他の PC が書き込み中のため %.1f 秒後に読み直します（%d/%d）: %s",
                                  wait, attempt + 1, self.retries, exc)
                    time.sleep(wait)
                    continue
                raise self._translate(exc, table, db_path)
            except sqlite3.DatabaseError as exc:
                raise self._translate(exc, table, db_path)
        else:  # pragma: no cover - break しなかった場合
            raise self._translate(last or sqlite3.OperationalError("database is locked"), table, db_path)

        warnings: List[str] = []
        date_cols = [bool(_DATE_NAME.search(n)) or any(k in (decl.get(n) or "").upper() for k in ("DATE", "TIME"))
                     for n in names]
        out_rows: List[List[Optional[str]]] = []
        bad = set()
        for r in rows:
            row: List[Optional[str]] = []
            for i, v in enumerate(r):
                text, ok = to_text(v, date_cols[i])
                if not ok:
                    bad.add(names[i])
                row.append(text)
            out_rows.append(row)
        for n in sorted(bad):
            warnings.append("文字列化できない値: フィールド[%s]（バイナリ）" % n)
        if journal == "wal":
            warnings.append("データベースが WAL モードです。共有フォルダーでは他の PC から正しく読めないことがあります"
                            "（DELETE モードを推奨）")
        elapsed = int((time.monotonic() - started) * 1000)
        self.log.info("[SQLite] 読込 %d 件 / %d 項目 / %d ms（journal_mode=%s）", len(out_rows), len(names), elapsed, journal)
        return MasterTable(names, [0] * len(names), out_rows, len(out_rows), db_path, read_ms=elapsed,
                           warnings=warnings, extra={"journal_mode": journal, "sqlite_version": sqlite3.sqlite_version})

    def _read_once(self, uri: str, table: str):
        # isolation_level=None: 自分で BEGIN/COMMIT する。check_same_thread=False は不要（関数内で完結）
        con = sqlite3.connect(uri, uri=True, timeout=self.timeout_sec, isolation_level=None)
        try:
            con.execute("PRAGMA query_only = ON")
            journal = str(con.execute("PRAGMA journal_mode").fetchone()[0]).lower()
            con.execute("BEGIN")
            try:
                decl = {row[1]: row[2] for row in con.execute("PRAGMA table_info(%s)" % _quote(table))}
                if not decl:
                    raise sqlite3.OperationalError("no such table: %s" % table)
                try:
                    cur = con.execute("SELECT * FROM %s ORDER BY rowid" % _quote(table))
                except sqlite3.OperationalError as exc:
                    if "rowid" not in str(exc).lower():
                        raise
                    cur = con.execute("SELECT * FROM %s" % _quote(table))   # WITHOUT ROWID 表
                names = [d[0] for d in cur.description]
                rows = cur.fetchall()
            finally:
                con.execute("COMMIT")
            return names, rows, decl, journal
        finally:
            con.close()

    def _translate(self, exc: Exception, table: str, db_path: str = "") -> DataReadError:
        msg = str(exc)
        low = msg.lower()
        if "readonly" in low and db_path and os.path.exists(db_path + "-journal"):
            return DataReadError("OPEN", -1, "書き込み途中で止まった跡（%s-journal）があるため読めません。"
                                 "書き込み側のツールで一度データベースを開くと元に戻ります" % os.path.basename(db_path),
                                 "sqlite")
        if "no such table" in low:
            return DataReadError("OPEN", -1, "テーブル「%s」がありません" % table, "sqlite")
        if _is_busy(exc):
            return DataReadError("READ", -1, "他の PC が書き込み中のため読めませんでした（%d 回やり直しました）。"
                                 "少し待ってから［最新に更新］を押してください" % self.retries, "sqlite")
        if "not a database" in low or "malformed" in low:
            return DataReadError("OPEN", -1, "SQLite のデータベースとして読めません（ファイルの破損・形式違いの可能性）: %s" % msg,
                                 "sqlite")
        if "unable to open" in low or "readonly" in low:
            return DataReadError("CONNECT", -1, "ファイルを開けません（場所・アクセス権を確認してください）: %s" % msg, "sqlite")
        return DataReadError("READ", -1, msg, "sqlite")
