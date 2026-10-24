"""テスト共通。

Windows 以外では Windows NLS API が無いため FallbackEngine を使う。
Windows 上では WindowsNlsEngine（本番と同じ）でも同じテストが通ることを確認する。
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.models.coil_master import MasterTable  # noqa: E402
from app.repositories.access_repository import AccessReadError, DumpFileReader  # noqa: E402
from app.services.vba_compat import FallbackEngine, TextEngine, create_engine  # noqa: E402

SAMPLE = ROOT / "data" / "sample" / "coil_master_sample.tsv"
FILTER_NOS = json.loads((ROOT / "config" / "coilmaster.json").read_text(encoding="utf-8"))["filter_nos"]


def engine(instr_mode: str = "window", strconv_mode: str = "ansi_roundtrip", trim_chars: str = " \u3000") -> TextEngine:
    """テスト用エンジン。環境変数 TEST_ENGINE=windows で Windows NLS を強制。"""
    prefer = os.environ.get("TEST_ENGINE", "fallback")
    return create_engine("", instr_mode, strconv_mode, trim_chars, prefer)


def null_logger(name: str = "test") -> logging.Logger:
    log = logging.getLogger("tests." + name)
    log.handlers[:] = [logging.NullHandler()]
    log.propagate = False
    return log


class ListLogger(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: List[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


def capture_logger(name: str = "capture"):
    log = logging.getLogger("tests." + name)
    h = ListLogger()
    log.handlers[:] = [h]
    log.setLevel(logging.INFO)
    log.propagate = False
    return log, h


class FakeSettings:
    def __init__(self, filter_nos: str = FILTER_NOS, lb1_index_mode: str = "selected_row"):
        self.db_folder = "\\\\server\\share\\"
        self.db_file = "test.accdb"
        self.table_name = "コイル包装仕様マスタ"
        self.target_url = "http://example.invalid/#!/home?mode=hosoShiyoshoEtsuran"
        self.filter_nos = filter_nos
        self.lb1_index_mode = lb1_index_mode

    @property
    def db_path(self) -> str:
        return self.db_folder + self.db_file


class FakeReader:
    def __init__(self, fields: List[str], rows: List[List[Optional[str]]], error: Optional[AccessReadError] = None):
        self.fields = fields
        self.rows = rows
        self.error = error
        self.calls = 0

    def read_table(self, db_path: str, table: str) -> MasterTable:
        self.calls += 1
        if self.error:
            raise self.error
        return MasterTable(list(self.fields), [202] * len(self.fields), [list(r) for r in self.rows],
                           len(self.rows), db_path)


def sample_reader() -> DumpFileReader:
    return DumpFileReader(SAMPLE, null_logger("reader"))


def make_sample_sqlite(path: Path, table: str = "コイル包装仕様マスタ", journal_mode: str = "delete") -> Path:
    """サンプル（TSV）と同じ内容の SQLite を作る。実データと同じく型なしの列・値はすべて文字列。"""
    import sqlite3

    t = sample_reader().read_table("", table)
    con = sqlite3.connect(str(path))
    try:
        con.execute("PRAGMA journal_mode=%s" % journal_mode)
        cols = ", ".join('"%s"' % n.replace('"', '""') for n in t.field_names)
        con.execute('CREATE TABLE "%s" (%s)' % (table, cols))
        con.executemany('INSERT INTO "%s" VALUES (%s)' % (table, ",".join("?" * len(t.field_names))), t.rows)
        con.commit()
    finally:
        con.close()
    return path


def read_logs(logs_dir: Path, kind: str = "", ext: str = "log", tool_id: str = "coilspec") -> str:
    """新しい決まりのログ（logs\\<ツールID>\\<ツールID>_[種類_]<PC>_<日付>.log）を全部つないで返す。"""
    from app_core.log_output import pc_name

    d = Path(logs_dir) / tool_id
    prefix = "%s_%s%s_" % (tool_id, kind + "_" if kind else "", pc_name())
    files = sorted(p for p in d.glob("%s*.%s" % (tool_id, ext)) if p.name.startswith(prefix)) if d.is_dir() else []
    return "".join(p.read_text(encoding="utf-8") for p in files)


class TempEnv:
    """設定フォルダーとローカル領域を一時フォルダーへ向ける。"""

    def __init__(self, data_source: str = "dump_file", **overrides):
        self.dir = Path(tempfile.mkdtemp(prefix="coilapp_test_"))
        self.cfg = self.dir / "config"
        self.local = self.dir / "local"
        shutil.copytree(ROOT / "config", self.cfg)
        cm = json.loads((self.cfg / "coilmaster.json").read_text(encoding="utf-8"))
        cm["data_source"] = data_source
        cm["dump_file"] = str(SAMPLE)
        cm.update(overrides.pop("coilmaster", {}))
        (self.cfg / "coilmaster.json").write_text(json.dumps(cm, ensure_ascii=False), encoding="utf-8")
        app = json.loads((self.cfg / "app_config.json").read_text(encoding="utf-8"))
        app.update(overrides.pop("app", {}))
        (self.cfg / "app_config.json").write_text(json.dumps(app, ensure_ascii=False), encoding="utf-8")
        compat = json.loads((self.cfg / "vba_compat.json").read_text(encoding="utf-8"))
        compat["text_engine"] = os.environ.get("TEST_ENGINE", "fallback")
        (self.cfg / "vba_compat.json").write_text(json.dumps(compat, ensure_ascii=False), encoding="utf-8")
        self._old = {}

    def __enter__(self) -> "TempEnv":
        for k, v in (("APP_CONFIG_DIR", str(self.cfg)), ("APP_LOCAL_BASE", str(self.local))):
            self._old[k] = os.environ.get(k)
            os.environ[k] = v
        return self

    def __exit__(self, *exc) -> None:
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.dir, ignore_errors=True)


__all__ = ["read_logs", "make_sample_sqlite", "engine", "FallbackEngine", "FakeReader", "FakeSettings", "sample_reader", "null_logger",
           "capture_logger", "TempEnv", "ROOT", "SAMPLE", "FILTER_NOS", "AccessReadError"]
