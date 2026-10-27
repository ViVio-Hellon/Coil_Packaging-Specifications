"""アプリ共通設定（config/app_config.json）の読込と検証。"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict

from .paths import APP_ROOT


class ConfigError(Exception):
    """設定ファイルが読めない・壊れている・値が不正。"""

    def __init__(self, path: Path, message: str):
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message


def config_dir() -> Path:
    return Path(os.environ.get("APP_CONFIG_DIR") or (APP_ROOT / "config"))


def load_json(name: str) -> Dict[str, Any]:
    path = config_dir() / name
    try:
        with open(path, "r", encoding="utf-8-sig") as fp:
            data = json.load(fp)
    except FileNotFoundError:
        raise ConfigError(path, "設定ファイルが見つかりません")
    except json.JSONDecodeError as exc:
        raise ConfigError(path, f"JSONの形式が正しくありません（{exc.lineno}行 {exc.colno}列: {exc.msg}）")
    except OSError as exc:
        raise ConfigError(path, f"設定ファイルを読めません（{exc}）")
    if not isinstance(data, dict):
        raise ConfigError(path, "最上位はオブジェクト（{ }）である必要があります")
    return data


def _get(data: Dict[str, Any], key: str, typ, default, path: Path):
    value = data.get(key, default)
    if typ is float and isinstance(value, int) and not isinstance(value, bool):
        value = float(value)
    if typ is int and isinstance(value, bool):
        raise ConfigError(path, f"{key} は整数で指定してください")
    if not isinstance(value, typ):
        raise ConfigError(path, f"{key} の型が正しくありません（{typ.__name__} を指定）")
    return value


@dataclass
class MonitorConfig:
    heartbeat_interval_sec: int = 15
    hidden_heartbeat_interval_sec: int = 60
    foreground_timeout_sec: int = 120
    background_timeout_sec: int = 0          # 0 = バックグラウンド中は心拍が止まっても失効させない
    auto_exit_enabled: bool = True
    auto_exit_idle_minutes: float = 30.0
    resume_grace_sec: int = 300
    sleep_gap_threshold_sec: int = 30
    watchdog_interval_sec: float = 5.0
    lost_client_retention_sec: int = 3600
    # 「閉じた」合図が無いまま心拍が途絶えた画面（表示中のまま止まった・ブラウザーだけ遅れて復帰など）を
    # 開いているものとみなして自動終了を止めておく時間。0 = 止めない（途絶後 auto_exit_idle_minutes で終了）
    silent_client_hold_sec: int = 43200

    def to_client(self) -> Dict[str, Any]:
        return {
            "heartbeat_ms": self.heartbeat_interval_sec * 1000,
            "hidden_heartbeat_ms": self.hidden_heartbeat_interval_sec * 1000,
            "sleep_gap_ms": self.sleep_gap_threshold_sec * 1000,
        }


@dataclass
class AppConfig:
    app_id: str
    app_name: str
    version: str
    host: str = "127.0.0.1"
    port: int = 18765
    port_fallback_count: int = 5
    startup_timeout_sec: int = 90
    log_level: str = "INFO"
    log_tool_id: str = "coilspec"        # ログのフォルダー名・ファイル名の先頭（半角英小文字）
    log_output_dir: str = ""             # ログの出力パス（空 = この端末のローカル logs）
    log_retention_days: int = 90         # この端末のログを残す日数（0 = 消さない）
    log_shared_retry_sec: float = 60.0   # 出力パスに書けなかったとき、ローカルに書きながら再試行する間隔
    monitor: MonitorConfig = field(default_factory=MonitorConfig)


def load_app_config() -> AppConfig:
    data = load_json("app_config.json")
    path = config_dir() / "app_config.json"
    app_id = _get(data, "app_id", str, "", path).strip()
    if not app_id or any(c in app_id for c in '\\/:*?"<>| '):
        raise ConfigError(path, "app_id はフォルダー名に使える英数字で指定してください")
    cfg = AppConfig(
        app_id=app_id,
        app_name=_get(data, "app_name", str, app_id, path),
        version=_get(data, "version", str, "0.0.0", path),
        host=_get(data, "host", str, "127.0.0.1", path),
        port=_get(data, "port", int, 18765, path),
        port_fallback_count=_get(data, "port_fallback_count", int, 5, path),
        startup_timeout_sec=_get(data, "startup_timeout_sec", int, 90, path),
    )
    if cfg.host not in ("127.0.0.1", "localhost"):
        raise ConfigError(path, "host は 127.0.0.1 のみ対応です（社内PCのローカル利用専用）")
    if not (1024 <= cfg.port <= 65535):
        raise ConfigError(path, "port は 1024～65535 で指定してください")
    if not (0 <= cfg.port_fallback_count <= 50):
        raise ConfigError(path, "port_fallback_count は 0～50 で指定してください")
    logging_cfg = data.get("logging", {})
    if not isinstance(logging_cfg, dict):
        raise ConfigError(path, "logging はオブジェクトで指定してください")
    cfg.log_level = _get(logging_cfg, "level", str, "INFO", path).upper()
    cfg.log_tool_id = _get(logging_cfg, "tool_id", str, "coilspec", path)
    cfg.log_output_dir = _get(logging_cfg, "output_dir", str, "", path).strip()
    cfg.log_retention_days = _get(logging_cfg, "retention_days", int, 90, path)
    cfg.log_shared_retry_sec = _get(logging_cfg, "shared_retry_sec", float, 60.0, path)
    from .log_output import TOOL_ID_RE
    if not TOOL_ID_RE.match(cfg.log_tool_id):
        raise ConfigError(path, "logging.tool_id は半角英小文字（2 文字目以降は数字も可）で指定してください")
    if cfg.log_retention_days < 0 or cfg.log_shared_retry_sec <= 0:
        raise ConfigError(path, "logging.retention_days は 0 以上、shared_retry_sec は正の数で指定してください")

    mon = data.get("monitor", {})
    if not isinstance(mon, dict):
        raise ConfigError(path, "monitor はオブジェクトで指定してください")
    defaults = MonitorConfig()
    cfg.monitor = MonitorConfig(
        heartbeat_interval_sec=_get(mon, "heartbeat_interval_sec", int, defaults.heartbeat_interval_sec, path),
        hidden_heartbeat_interval_sec=_get(mon, "hidden_heartbeat_interval_sec", int, defaults.hidden_heartbeat_interval_sec, path),
        foreground_timeout_sec=_get(mon, "foreground_timeout_sec", int, defaults.foreground_timeout_sec, path),
        background_timeout_sec=_get(mon, "background_timeout_sec", int, defaults.background_timeout_sec, path),
        auto_exit_enabled=_get(mon, "auto_exit_enabled", bool, defaults.auto_exit_enabled, path),
        auto_exit_idle_minutes=_get(mon, "auto_exit_idle_minutes", float, defaults.auto_exit_idle_minutes, path),
        resume_grace_sec=_get(mon, "resume_grace_sec", int, defaults.resume_grace_sec, path),
        sleep_gap_threshold_sec=_get(mon, "sleep_gap_threshold_sec", int, defaults.sleep_gap_threshold_sec, path),
        watchdog_interval_sec=_get(mon, "watchdog_interval_sec", float, defaults.watchdog_interval_sec, path),
        lost_client_retention_sec=_get(mon, "lost_client_retention_sec", int, defaults.lost_client_retention_sec, path),
        silent_client_hold_sec=_get(mon, "silent_client_hold_sec", int, defaults.silent_client_hold_sec, path),
    )
    m = cfg.monitor
    if m.heartbeat_interval_sec < 1 or m.foreground_timeout_sec <= m.heartbeat_interval_sec:
        raise ConfigError(path, "foreground_timeout_sec は heartbeat_interval_sec より大きくしてください")
    if m.background_timeout_sec < 0 or m.watchdog_interval_sec <= 0 or m.silent_client_hold_sec < 0:
        raise ConfigError(path, "monitor の値が正しくありません")
    return cfg
