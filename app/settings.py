"""業務設定（VBA の定数を設定ファイルへ移したもの）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import List

from app_core.config import ConfigError, config_dir, load_json
from app_core.paths import APP_ROOT

from .services.vba_compat import DICT_MODES, INSTR_MODES, STRCONV_MODES


def _str(data: dict, key: str, path: Path, default=None, allow_empty: bool = False) -> str:
    value = data.get(key, default)
    if not isinstance(value, str):
        raise ConfigError(path, "%s は文字列で指定してください" % key)
    if not allow_empty and value == "":
        raise ConfigError(path, "%s が空です" % key)
    return value


@dataclass
class CoilMasterSettings:
    data_source: str                 # sqlite / access / dump_file（開発・デモ用）
    db_folder: str                   # VBA: PATH_AIM_参照
    db_file: str                     # VBA: DB_FILE
    table_name: str                  # VBA: TBL_NAME
    provider: str                    # VBA: "Microsoft.ACE.OLEDB.12.0"
    target_url: str                  # VBA: TARGET_URL
    filter_nos: str                  # VBA: FILTER_NOS（カンマ区切り文字列のまま保持）
    dump_file: Path
    cscript_paths: List[str]
    cscript_timeout_sec: int
    lb1_index_mode: str              # selected_row（修正） / vba_raw_index（VBA と同じ不具合を再現。照合用）
    search_fields: List[str] = field(default_factory=lambda: ["納入先名", "用途名", "包装仕様書№"])
    data_cache_minutes: float = 10.0  # 画面を開いたときに直近の読込データを使う時間（0 = 毎回読む）
    sqlite_busy_timeout_sec: float = 5.0    # 他の PC が書き込み中のとき 1 回の読込で待つ秒数
    sqlite_retries: int = 3                 # それでも読めないときのやり直し回数
    sqlite_retry_wait_sec: float = 1.0      # やり直しの間隔（1 回目 1 秒、2 回目 2 秒…）
    freshness_check_sec: int = 60           # 画面がマスタの更新・日付の変化を確かめる間隔（0 = 確かめない）

    @property
    def source_label(self) -> str:
        return {"sqlite": "SQLite", "access": "Access"}.get(self.data_source, "開発用ファイル")

    @property
    def allowed_extensions(self) -> tuple:
        if self.data_source == "sqlite":
            return (".sqlite3", ".sqlite", ".db")
        if self.data_source == "access":
            return (".accdb", ".mdb")
        return (".sqlite3", ".sqlite", ".db", ".accdb", ".mdb", ".tsv", ".txt")

    @property
    def db_path(self) -> str:
        # VBA: dbPath = PATH_AIM_参照 & DB_FILE（単純連結）
        return self.db_folder + self.db_file


@dataclass
class VbaCompatSettings:
    text_engine: str = "auto"        # auto / windows / fallback
    locale: str = ""                 # "" = ユーザー既定（VBA と同じ）
    instr_mode: str = "window"
    strconv_mode: str = "ansi_roundtrip"
    trim_chars: str = " \u3000"
    dict_mode: str = "text_compare"   # Dictionary のキー比較: text_compare（StrComp と同じ）/ ignore_case


@dataclass
class MaintenanceSettings:
    output_dir: str = ""
    preview_rows: int = 200
    max_upload_mb: int = 50
    duplicate_compare: str = "ignore_case"
    duplicate_scope: str = "row"       # row（重複行を丸ごと削除） / excel_range（VBA と同じく 1～88 列だけ詰める）
    narrow_mode: str = "intent"        # intent（英数・記号・空白だけ半角） / vba（StrConv vbNarrow と同じ）
    sessions_max: int = 5
    extra: dict = field(default_factory=dict)


def _minutes(data: dict, key: str, path: Path, default: float) -> float:
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise ConfigError(path, "%s は 0 以上の数で指定してください" % key)
    return float(value)


def config_revision(name: str) -> str:
    """設定ファイルの版（内容のハッシュ）。他の人が先に変更したかの確認に使う。"""
    from .repositories.settings_repository import revision_of

    try:
        return revision_of((config_dir() / name).read_bytes())
    except OSError:
        return ""


def _str_list(data: dict, key: str, path: Path, default: List[str]) -> List[str]:
    value = data.get(key, default)
    if not isinstance(value, list) or not value or not all(isinstance(v, str) and v for v in value):
        raise ConfigError(path, "%s は文字列の配列で指定してください" % key)
    return value


def load_coilmaster_settings() -> CoilMasterSettings:
    data = load_json("coilmaster.json")
    path = config_dir() / "coilmaster.json"
    source = _str(data, "data_source", path, "sqlite")
    if source not in ("sqlite", "access", "dump_file"):
        raise ConfigError(path, "data_source は sqlite / access / dump_file のいずれかを指定してください")
    sq = data.get("sqlite", {})
    if not isinstance(sq, dict):
        raise ConfigError(path, "sqlite はオブジェクトで指定してください")
    busy = _minutes(sq, "busy_timeout_sec", path, 5.0)
    retry_wait = _minutes(sq, "retry_wait_sec", path, 1.0)
    retries = sq.get("retries", 3)
    if isinstance(retries, bool) or not isinstance(retries, int) or not 0 <= retries <= 20:
        raise ConfigError(path, "sqlite.retries は 0～20 の整数で指定してください")
    fresh = data.get("freshness_check_sec", 60)
    if isinstance(fresh, bool) or not isinstance(fresh, int) or fresh < 0:
        raise ConfigError(path, "freshness_check_sec は 0 以上の整数で指定してください")
    cs = data.get("cscript", {})
    if not isinstance(cs, dict):
        raise ConfigError(path, "cscript はオブジェクトで指定してください")
    paths = cs.get("paths", ["%SystemRoot%\\System32\\cscript.exe", "%SystemRoot%\\SysWOW64\\cscript.exe"])
    if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
        raise ConfigError(path, "cscript.paths は文字列の配列で指定してください")
    timeout = cs.get("timeout_sec", 120)
    if not isinstance(timeout, int) or timeout <= 0:
        raise ConfigError(path, "cscript.timeout_sec は正の整数で指定してください")
    mode = _str(data, "lb1_index_mode", path, "selected_row")
    if mode not in ("selected_row", "vba_raw_index"):
        raise ConfigError(path, "lb1_index_mode は selected_row または vba_raw_index を指定してください")
    dump = Path(_str(data, "dump_file", path, "data/sample/coil_master_sample.tsv"))
    if not dump.is_absolute():
        dump = APP_ROOT / dump
    return CoilMasterSettings(
        data_source=source,
        db_folder=_str(data, "db_folder", path),
        db_file=_str(data, "db_file", path),
        table_name=_str(data, "table_name", path),
        provider=_str(data, "provider", path, "Microsoft.ACE.OLEDB.12.0"),
        target_url=_str(data, "target_url", path),
        filter_nos=_str(data, "filter_nos", path, "", allow_empty=True),
        dump_file=dump,
        cscript_paths=paths,
        cscript_timeout_sec=timeout,
        lb1_index_mode=mode,
        search_fields=_str_list(data, "search_fields", path, ["納入先名", "用途名", "包装仕様書№"]),
        data_cache_minutes=_minutes(data, "data_cache_minutes", path, 10.0),
        sqlite_busy_timeout_sec=busy,
        sqlite_retries=retries,
        sqlite_retry_wait_sec=retry_wait,
        freshness_check_sec=fresh,
    )


def load_vba_compat_settings() -> VbaCompatSettings:
    data = load_json("vba_compat.json")
    path = config_dir() / "vba_compat.json"
    s = VbaCompatSettings(
        text_engine=_str(data, "text_engine", path, "auto"),
        locale=_str(data, "locale", path, "", allow_empty=True),
        instr_mode=_str(data, "instr_mode", path, "window"),
        strconv_mode=_str(data, "strconv_mode", path, "ansi_roundtrip"),
        trim_chars=_str(data, "trim_chars", path, " \u3000"),
        dict_mode=_str(data, "dict_mode", path, "text_compare"),
    )
    if s.dict_mode not in DICT_MODES:
        raise ConfigError(path, "dict_mode は %s を指定してください" % " / ".join(DICT_MODES))
    if s.text_engine not in ("auto", "windows", "fallback"):
        raise ConfigError(path, "text_engine は auto / windows / fallback を指定してください")
    if s.instr_mode not in INSTR_MODES:
        raise ConfigError(path, "instr_mode は %s を指定してください" % " / ".join(INSTR_MODES))
    if s.strconv_mode not in STRCONV_MODES:
        raise ConfigError(path, "strconv_mode は %s を指定してください" % " / ".join(STRCONV_MODES))
    return s


def load_maintenance_settings() -> MaintenanceSettings:
    data = load_json("maintenance.json")
    path = config_dir() / "maintenance.json"
    s = MaintenanceSettings(
        output_dir=_str(data, "output_dir", path, "", allow_empty=True),
        preview_rows=int(data.get("preview_rows", 200)),
        max_upload_mb=int(data.get("max_upload_mb", 50)),
        duplicate_compare=_str(data, "duplicate_compare", path, "ignore_case"),
        sessions_max=int(data.get("sessions_max", 5)),
        duplicate_scope=_str(data, "duplicate_scope", path, "row"),
        narrow_mode=_str(data, "narrow_mode", path, "intent"),
    )
    if s.duplicate_scope not in ("row", "excel_range"):
        raise ConfigError(path, "duplicate_scope は row または excel_range を指定してください")
    if s.narrow_mode not in ("intent", "vba"):
        raise ConfigError(path, "narrow_mode は intent または vba を指定してください")
    if s.duplicate_compare not in ("ignore_case", "exact"):
        raise ConfigError(path, "duplicate_compare は ignore_case または exact を指定してください")
    if s.preview_rows <= 0 or s.max_upload_mb <= 0 or s.sessions_max <= 0:
        raise ConfigError(path, "preview_rows / max_upload_mb / sessions_max は正の整数で指定してください")
    return s
