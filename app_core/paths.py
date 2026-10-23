"""アプリ本体とユーザー別ローカル領域のパス管理（基盤仕様書 2.7 / 4.6）。"""
from __future__ import annotations

from pathlib import Path

from .bootstrap import local_base_for

APP_ROOT = Path(__file__).resolve().parent.parent


class RuntimePaths:
    """%LOCALAPPDATA%\\<ApplicationId> 配下の実行時フォルダー。"""

    def __init__(self, app_id: str):
        self.app_id = app_id
        self.base = local_base_for(app_id)
        self.runtime = self.base / "runtime"
        self.logs = self.base / "logs"
        self.pycache = self.base / "pycache"
        self.cache = self.base / "cache"
        self.work = self.base / "work"
        self.backup = self.base / "backup"

    @property
    def instance_file(self) -> Path:
        return self.runtime / "instance.json"

    @property
    def launch_status_js(self) -> Path:
        return self.runtime / "launch_status.js"

    @property
    def loading_html(self) -> Path:
        return self.runtime / "loading.html"

    @property
    def output_dir(self) -> Path:
        return self.work / "output"

    def ensure(self) -> "RuntimePaths":
        for p in (self.runtime, self.logs, self.pycache, self.cache, self.work, self.backup):
            p.mkdir(parents=True, exist_ok=True)
        return self

    def describe(self) -> dict:
        return {
            "base": str(self.base),
            "runtime": str(self.runtime),
            "logs": str(self.logs),
            "work": str(self.work),
        }
