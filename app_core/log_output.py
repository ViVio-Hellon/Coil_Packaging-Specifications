"""ログの出力（日報複合ツールと同じ置き場所・名前の決まり）。

置き場所:  <ログの出力パス>\\<ツールID>\\
           出力パスが未設定・届かないときは、この端末の
           %LOCALAPPDATA%\\<アプリID>\\logs\\<ツールID>\\ に同じ形で書く
ファイル名: <ツールID>_[<種類>_]<PC名>_<日付>.log / .jsonl
           例) coilspec_PC01_20261024.log（業務処理）
               coilspec_サーバー_PC01_20261024.log
               coilspec_記録_PC01_20261024.jsonl（出来事の記録）

* PC 名を必ず入れる（共有フォルダーで何台もが同じファイルに書かない）
* ログが書けなくてもアプリは止めない（書き込みは別スレッド。共有に書けなければローカルへ）
* ファイルは書くたびに開いて閉じる（共有フォルダーのファイルを開いたままにしない）
* 前の場所・前の名前のログ（logs\\app.log など）は、移さない・消さない・もう書かない。
  画面でログを見る・探すときは、それも読む
* 古いログを消すのは、このツールの、この端末（PC 名）のファイルだけ。ほかのツールのフォルダーは触らない
"""
from __future__ import annotations

import json
import logging
import os
import queue
import re
import socket
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

TOOL_ID_RE = re.compile(r"^[a-z][a-z0-9]*$")
_BAD_NAME = re.compile(r'[\\/:*?"<>|\s]+')

# ロガー名 → ファイルの種類（"" は種類なし = 主なログ）
LOG_KINDS = {
    "app": "",                # 業務処理（VBA の DebugLog に相当）
    "server": "サーバー",      # Web サーバーの起動・停止・終了理由・要求処理の例外
    "monitor": "接続監視",     # ブラウザー接続の監視・自動終了の判断
    "launcher": "起動",        # 起動処理（start_app / launch_guard）
    "stop": "停止",            # stop.bat（process_manager）
}
KIND_RECORD = "記録"           # 出来事の記録（jsonl）
KIND_STDOUT = "サーバー出力"   # サーバーが起動直後に落ちたときの出力
KIND_VBS = "起動入口"          # Start.vbs

# 前の場所（%LOCALAPPDATA%\<アプリID>\logs 直下）に前の名前で書いていたログ。読むだけ
LEGACY_NAMES = ("app.log", "server.log", "monitor.log", "launcher.log", "launcher_vbs.log", "server_stdout.log")
_LEGACY_RE = re.compile(r"^(app|server|monitor|launcher)\.log\.\d+$")

FORMAT = "%(asctime)s | %(levelname)-5s | pid=%(process)d | %(name)s | %(message)s"
DATEFMT = "%Y/%m/%d %H:%M:%S"


def safe_name(text: str, default: str) -> str:
    text = _BAD_NAME.sub("-", (text or "").strip()).strip("-.")
    return text or default


def pc_name() -> str:
    """PC 名（Windows の COMPUTERNAME。無ければホスト名）。ファイル名に使えない文字は - に置き換える。"""
    name = os.environ.get("COMPUTERNAME") or socket.gethostname() or ""
    return safe_name(name.split(".")[0], "UNKNOWN-PC")


def user_name() -> str:
    name = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    if not name:
        try:
            import getpass

            name = getpass.getuser()
        except Exception:
            name = ""
    return name


def run_with_timeout(fn: Callable[[], Any], timeout: float) -> Tuple[bool, Any]:
    """共有フォルダーが応答しないときに待ち続けない。戻り値: (時間内に終わったか, 結果)。例外は None 扱い。"""
    box: Dict[str, Any] = {}

    def run() -> None:
        try:
            box["v"] = fn()
        except Exception:
            box["v"] = None

    t = threading.Thread(target=run, name="log-probe", daemon=True)
    t.start()
    t.join(timeout)
    return (not t.is_alive()), box.get("v")


class LogDestination:
    """書き先の決定とファイルへの追記（例外を外へ出さない）。"""

    def __init__(self, tool_id: str, output_dir: str, local_logs: Path, retry_sec: float = 60.0,
                 probe_timeout: float = 3.0, pc: Optional[str] = None, clock: Callable[[], float] = time.monotonic):
        if not TOOL_ID_RE.match(tool_id or ""):
            raise ValueError("ツールID は半角英小文字で始まる英小文字・数字にしてください: %r" % tool_id)
        self.tool_id = tool_id
        self.output_dir = (output_dir or "").strip()
        self.local_logs = Path(local_logs)
        self.local_dir = self.local_logs / tool_id
        self.shared_dir = Path(self.output_dir) / tool_id if self.output_dir else None
        self.retry_sec = retry_sec
        self.probe_timeout = probe_timeout
        self.pc = pc or pc_name()
        self._clock = clock
        self._lock = threading.Lock()
        self._down_until = 0.0
        self._shared_ready = False
        self.last_error = ""
        self.last_where = ""
        self._fallback_noted: set = set()

    # ------------------------------------------------------------------ 名前
    def file_name(self, kind: str, ext: str, when: Optional[float] = None) -> str:
        day = time.strftime("%Y%m%d", time.localtime(when if when is not None else time.time()))
        parts = [self.tool_id] + ([kind] if kind else []) + [self.pc, day]
        return "_".join(parts) + "." + ext

    # ------------------------------------------------------------------ 書き先
    def _shared_usable(self) -> bool:
        """出力パスがあり、届くか。届かなければ一定時間はローカルを使う（毎回待たない）。"""
        if self.shared_dir is None:
            return False
        with self._lock:
            if self._clock() < self._down_until:
                return False
            if self._shared_ready:
                return True
        # 出力パス自体は作らない（ドライブの割り当て漏れなどで意図しない場所に作らないため）
        done, ok = run_with_timeout(lambda: os.path.isdir(self.output_dir), self.probe_timeout)
        if not done or not ok:
            self._mark_down("出力パスに届きません" if not done else "出力パスがありません: %s" % self.output_dir)
            return False
        try:
            self.shared_dir.mkdir(exist_ok=True)
        except OSError as exc:
            self._mark_down("フォルダーを作れません: %s" % exc)
            return False
        with self._lock:
            self._shared_ready = True
        return True

    def _mark_down(self, why: str) -> None:
        with self._lock:
            self._down_until = self._clock() + self.retry_sec
            self._shared_ready = False
            self.last_error = why

    def current_dir(self) -> Path:
        return self.shared_dir if self._shared_usable() else self.local_dir

    def append(self, kind: str, ext: str, text: str, when: Optional[float] = None) -> str:
        """追記する。戻り値: "shared" / "local" / ""（どこにも書けなかった）。"""
        name = self.file_name(kind, ext, when)
        if self._shared_usable():
            try:
                self._write(self.shared_dir / name, text)
                if self.last_where != "shared":
                    self._fallback_noted.clear()
                self.last_where = "shared"
                return "shared"
            except OSError as exc:
                self._mark_down("書き込めません: %s" % exc)
        try:
            self.local_dir.mkdir(parents=True, exist_ok=True)
            path = self.local_dir / name
            if self.shared_dir is not None and name not in self._fallback_noted:
                self._fallback_noted.add(name)
                if ext == "log":
                    text = "%s | NOTE  | 出力パスに書けないため、この端末のローカルに書きます（%s）\n%s" % (
                        time.strftime(DATEFMT), self.last_error, text)
            self._write(path, text)
            self.last_where = "local"
            return "local"
        except OSError as exc:
            self.last_error = "ローカルにも書けません: %s" % exc
            return ""

    @staticmethod
    def _write(path: Path, text: str) -> None:
        with open(str(path), "a", encoding="utf-8", newline="") as fp:
            fp.write(text)

    def open_stream_path(self, kind: str, ext: str = "log") -> Path:
        """子プロセスの出力先にするファイル（共有に届けば共有、無理ならローカル）。"""
        d = self.current_dir()
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            d = self.local_dir
            d.mkdir(parents=True, exist_ok=True)
        return d / self.file_name(kind, ext)

    def status(self) -> Dict[str, Any]:
        using_shared = self._shared_usable()
        return {
            "tool_id": self.tool_id, "pc": self.pc, "output_dir": self.output_dir,
            "shared_dir": str(self.shared_dir) if self.shared_dir else "",
            "local_dir": str(self.local_dir), "legacy_dir": str(self.local_logs),
            "using": "shared" if using_shared else "local",
            "current_dir": str(self.shared_dir if using_shared else self.local_dir),
            "last_error": self.last_error,
        }

    # ------------------------------------------------------------------ 一覧・片付け
    def _own_name_re(self, pc: Optional[str] = None):
        pc_part = re.escape(pc) if pc else r"[^_]+"
        return re.compile(r"^%s_(?:(?P<kind>.+)_)?(?P<pc>%s)_(?P<date>\d{8})(?:_\d{6})?\.(?P<ext>log|jsonl)$"
                          % (re.escape(self.tool_id), pc_part))

    def list_files(self, include_legacy: bool = True) -> List[Dict[str, Any]]:
        """このツールのログ（共有・ローカル）と、前の場所のログ。新しい順。ほかのツールのフォルダーは見ない。"""
        out: List[Dict[str, Any]] = []
        name_re = self._own_name_re()
        dirs = [("shared", self.shared_dir)] if self.shared_dir is not None and self._shared_usable() else []
        dirs.append(("local", self.local_dir))
        for where, d in dirs:
            try:
                entries = list(os.scandir(str(d)))
            except OSError:
                continue
            for e in entries:
                m = name_re.match(e.name)
                if not m or not e.is_file():
                    continue
                try:
                    st = e.stat()
                except OSError:
                    continue
                out.append({"where": where, "path": e.path, "name": e.name, "kind": m.group("kind") or "",
                            "pc": m.group("pc"), "date": m.group("date"), "size": st.st_size,
                            "mtime": st.st_mtime, "own_pc": m.group("pc") == self.pc})
        if include_legacy:
            try:
                for e in os.scandir(str(self.local_logs)):
                    if e.is_file() and (e.name in LEGACY_NAMES or _LEGACY_RE.match(e.name)):
                        st = e.stat()
                        out.append({"where": "legacy", "path": e.path, "name": e.name, "kind": "前の場所",
                                    "pc": self.pc, "date": time.strftime("%Y%m%d", time.localtime(st.st_mtime)),
                                    "size": st.st_size, "mtime": st.st_mtime, "own_pc": True})
            except OSError:
                pass
        out.sort(key=lambda f: (f["mtime"], f["name"]), reverse=True)
        return out

    def cleanup(self, retention_days: int, today: Optional[float] = None) -> List[str]:
        """保存期間を過ぎた、このツール・この端末のログを消す（前の場所のログは消さない）。"""
        if retention_days <= 0:
            return []
        limit = time.strftime("%Y%m%d", time.localtime((today or time.time()) - retention_days * 86400))
        name_re = self._own_name_re(self.pc)
        removed: List[str] = []
        dirs = [self.local_dir]
        if self.shared_dir is not None and self._shared_usable():
            dirs.insert(0, self.shared_dir)
        for d in dirs:
            try:
                entries = list(os.scandir(str(d)))
            except OSError:
                continue
            for e in entries:
                m = name_re.match(e.name)
                if m and m.group("date") < limit and e.is_file():
                    try:
                        os.remove(e.path)
                        removed.append(e.path)
                    except OSError:
                        pass
        return removed


class LogWriter:
    """書き込みを別スレッドで行う（共有フォルダーが遅い・届かないときも、画面の処理を待たせない）。"""

    def __init__(self, dest: LogDestination):
        self.dest = dest
        self._q: "queue.Queue" = queue.Queue()
        self._closed = False
        self._local_only = False
        self._inflight: list = []
        self._thread = threading.Thread(target=self._run, name="log-writer", daemon=True)
        self._thread.start()

    def put(self, kind: str, ext: str, text: str, when: float) -> None:
        if self._closed:
            self._write_batch([(kind, ext, text, when)])
            return
        self._q.put((kind, ext, text, when))

    def _run(self) -> None:
        while True:
            item = self._q.get()
            if item is None:
                self._q.task_done()
                return
            batch = [item]
            stop = False
            while len(batch) < 500:
                try:
                    nxt = self._q.get_nowait()
                except queue.Empty:
                    break
                if nxt is None:
                    stop = True
                    break
                batch.append(nxt)
            self._inflight = batch
            try:
                self._write_batch(batch)
            finally:
                self._inflight = []
                for _ in range(len(batch) + (1 if stop else 0)):
                    self._q.task_done()
            if stop:
                return

    def _write_batch(self, batch) -> None:
        # 同じファイル（種類・拡張子・日付）への行はまとめて 1 回で書く
        groups: Dict[Tuple[str, str, str], List[Any]] = {}
        for kind, ext, text, when in batch:
            key = (kind, ext, time.strftime("%Y%m%d", time.localtime(when)))
            g = groups.setdefault(key, [when, []])
            g[1].append(text if text.endswith("\n") else text + "\n")
        for (kind, ext, _day), (when, lines) in groups.items():
            if self._local_only:
                try:
                    self.dest.local_dir.mkdir(parents=True, exist_ok=True)
                    LogDestination._write(self.dest.local_dir / self.dest.file_name(kind, ext, when), "".join(lines))
                except OSError:
                    pass
            else:
                self.dest.append(kind, ext, "".join(lines), when)

    def flush(self, timeout: float = 5.0) -> bool:
        """書き終わるまで待つ（テスト・終了時）。"""
        end = time.monotonic() + timeout
        while self._q.unfinished_tasks:
            if time.monotonic() > end:
                return False
            time.sleep(0.01)
        return True

    def close(self, timeout: float = 5.0) -> None:
        """終了時。共有フォルダーが応答せず書き終わらない分は、ローカルに書いてから終わる。"""
        if self._closed:
            return
        self._closed = True
        self._q.put(None)
        self._thread.join(timeout)
        if self._thread.is_alive():
            # 共有フォルダーが応答しない。書きかけの分と残りをローカルに書く（重複しても失うよりよい）
            self._local_only = True
            rest = list(self._inflight)
            while True:
                try:
                    item = self._q.get_nowait()
                except queue.Empty:
                    break
                if item is not None:
                    rest.append(item)
            if rest:
                self._write_batch(rest)


class ToolLogHandler(logging.Handler):
    def __init__(self, writer: LogWriter, kind: str):
        super().__init__()
        self.writer = writer
        self.kind = kind

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.writer.put(self.kind, "log", self.format(record), record.created)
        except Exception:  # ログが原因でアプリを止めない
            pass


class EventRecorder:
    """出来事の記録（<ツールID>_記録_<PC>_<日付>.jsonl。1 行 1 件の JSON）。"""

    def __init__(self, writer: Optional[LogWriter], tool_id: str, version: str, pc: str):
        self.writer = writer
        self.base = {"tool": tool_id, "version": version, "pc": pc, "user": user_name(), "pid": os.getpid()}

    def record(self, event: str, ok: bool = True, message: str = "", **detail: Any) -> None:
        if self.writer is None:
            return
        now = time.time()
        row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now)), "event": event, "ok": ok}
        row.update(self.base)
        if message:
            row["message"] = message
        if detail:
            row["detail"] = detail
        try:
            self.writer.put(KIND_RECORD, "jsonl", json.dumps(row, ensure_ascii=False, default=str), now)
        except Exception:
            pass


class LogOutput:
    """1 プロセス分のログ出力（書き先・書き込みスレッド・記録）。"""

    def __init__(self, tool_id: str, output_dir: str, local_logs: Path, version: str = "",
                 retention_days: int = 90, retry_sec: float = 60.0, pc: Optional[str] = None):
        self.dest = LogDestination(tool_id, output_dir, local_logs, retry_sec, pc=pc)
        self.writer = LogWriter(self.dest)
        self.writer.owner = self
        self.events = EventRecorder(self.writer, tool_id, version, self.dest.pc)
        self.retention_days = retention_days
        self.last_cleanup: Dict[str, Any] = {}

    def handler(self, logger_name: str) -> ToolLogHandler:
        kind = LOG_KINDS.get(logger_name, safe_name(logger_name, "その他"))
        h = ToolLogHandler(self.writer, kind)
        h.setFormatter(logging.Formatter(FORMAT, DATEFMT))
        return h

    def cleanup(self) -> List[str]:
        removed = self.dest.cleanup(self.retention_days)
        self.last_cleanup = {"at": time.strftime(DATEFMT), "removed": len(removed)}
        return removed

    def status(self) -> Dict[str, Any]:
        st = self.dest.status()
        st.update(retention_days=self.retention_days, last_cleanup=self.last_cleanup)
        return st

    def flush(self, timeout: float = 5.0) -> bool:
        return self.writer.flush(timeout)

    def close(self, timeout: float = 5.0) -> None:
        self.writer.close(timeout)


def create_log_output(cfg, paths, version: str = "") -> LogOutput:
    """設定（app_config.json の logging）から作る。"""
    return LogOutput(cfg.log_tool_id, cfg.log_output_dir, paths.logs, version or cfg.version,
                     cfg.log_retention_days, cfg.log_shared_retry_sec)


class StreamToLog:
    """sys.stdout / sys.stderr の代わり。出力を <ツールID>_サーバー出力_<PC>_<日付>.log に行ごとに書く。"""

    def __init__(self, writer: LogWriter, kind: str = KIND_STDOUT, label: str = "stdout"):
        self.writer = writer
        self.kind = kind
        self.label = label
        self._buf = ""
        self._lock = threading.Lock()

    def write(self, text: str) -> int:
        with self._lock:
            self._buf += text
            while "\n" in self._buf:
                line, self._buf = self._buf.split("\n", 1)
                self.writer.put(self.kind, "log", "%s | %s | %s" % (time.strftime(DATEFMT), self.label, line),
                                time.time())
        return len(text)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False


def start_cleanup_thread(output: "LogOutput", log: logging.Logger, interval_sec: float = 86400.0) -> threading.Thread:
    """起動時と 1 日ごとに、保存期間を過ぎたこの端末のログを片付ける。"""

    def run() -> None:
        while True:
            try:
                removed = output.cleanup()
                if removed:
                    log.info("保存期間（%d 日）を過ぎたこの端末のログを %d 件削除しました", output.retention_days, len(removed))
            except Exception as exc:  # 片付けの失敗でアプリを止めない
                log.warning("古いログの片付けに失敗: %s", exc)
            time.sleep(interval_sec)

    t = threading.Thread(target=run, name="log-cleanup", daemon=True)
    t.start()
    return t


# ---------------------------------------------------------------------- 画面での表示・検索
def read_text(path: str, max_bytes: int = 1_000_000) -> str:
    """末尾 max_bytes を読む。Start.vbs の古いログ（UTF-16）にも対応。"""
    with open(path, "rb") as fp:
        fp.seek(0, os.SEEK_END)
        size = fp.tell()
        start = max(0, size - max_bytes)
        fp.seek(0)
        head = fp.read(2)
        fp.seek(start)
        raw = fp.read()
    if head in (b"\xff\xfe", b"\xfe\xff"):
        if start % 2:
            raw = raw[1:]
        if start == 0:
            raw = raw[2:]
        return raw.decode("utf-16-le" if head == b"\xff\xfe" else "utf-16-be", "replace")
    text = raw.decode("utf-8", "replace")
    if start > 0:
        text = text.split("\n", 1)[-1]   # 途中から読んだ最初の行は捨てる
    return text.lstrip("\ufeff")
