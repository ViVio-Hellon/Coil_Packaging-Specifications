"""コイル包装仕様表示 Web アプリ（業務機能）。

起動・監視などの基盤（app_core）とは分離し、ここでは
画面・API・業務ロジック・データアクセスを組み立てるだけにする。
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path

from app_core.context import CoreContext
from app_core.paths import APP_ROOT
from app_core.system_routes import register_system_routes
from app_core.web import WebApp

from .repositories.access_repository import AccessTableReader, CachedReader, DumpFileReader
from .repositories.sqlite_repository import SqliteTableReader
from .services.coilmaster_service import FormStore
from .services.maintenance_service import MaintenanceService
from .services.vba_compat import TextEngine, create_engine
from .settings import (CoilMasterSettings, MaintenanceSettings, VbaCompatSettings, config_revision,
                       load_coilmaster_settings, load_maintenance_settings, load_vba_compat_settings)

APP_DIR = Path(__file__).resolve().parent


@dataclass
class AppServices:
    core: CoreContext
    settings: CoilMasterSettings
    compat: VbaCompatSettings
    maint_settings: MaintenanceSettings
    engine: TextEngine
    reader: object
    forms: FormStore
    maintenance: MaintenanceService
    settings_rev: str = ""
    _settings_lock: threading.Lock = field(default_factory=threading.Lock)

    def refresh_settings(self) -> bool:
        """coilmaster.json が（別の PC のマスタ整備画面などで）変更されていたら読み直す。

        アプリ本体を共有フォルダーに置くと、設定ファイルは全員で共有される。起動したままの
        PC が古い設定（DB の場所・右の一覧）を使い続けないよう、画面を開くたびに確かめる。"""
        rev = config_revision("coilmaster.json")
        if not rev or rev == self.settings_rev:
            return False
        log = self.core.loggers["app"]
        with self._settings_lock:
            if rev == self.settings_rev:
                return False
            try:
                new = load_coilmaster_settings()
            except Exception as exc:  # 書きかけ・書式誤りなら前の設定のまま
                log.warning("[設定] coilmaster.json を読み直せませんでした（前の設定を使います）: %s", exc)
                return False
            before = self.settings.db_path
            self.settings.__dict__.update(new.__dict__)    # 参照を持っている箇所にもそのまま反映
            self.reader = build_reader(self.core, self.settings)
            self.settings_rev = rev
            log.info("[設定] coilmaster.json の変更を反映しました（DB: %s → %s）", before, self.settings.db_path)
            return True


def build_reader(core: CoreContext, settings: CoilMasterSettings) -> CachedReader:
    applog = core.loggers["app"]
    if settings.data_source == "dump_file":
        applog.warning("data_source=dump_file（開発・デモ用データ）: %s", settings.dump_file)
        reader: object = DumpFileReader(settings.dump_file, applog)
    elif settings.data_source == "access":
        reader = AccessTableReader(core.paths.work, settings.cscript_paths, settings.cscript_timeout_sec,
                                   settings.provider, applog)
    else:
        reader = SqliteTableReader(settings.sqlite_busy_timeout_sec, settings.sqlite_retries, applog,
                                   settings.sqlite_retry_wait_sec)
    return CachedReader(reader, settings.data_cache_minutes * 60, applog)


def build_services(core: CoreContext) -> AppServices:
    rev = config_revision("coilmaster.json")
    settings = load_coilmaster_settings()
    compat = load_vba_compat_settings()
    maint = load_maintenance_settings()
    applog = core.loggers["app"]
    engine = create_engine(compat.locale, compat.instr_mode, compat.strconv_mode, compat.trim_chars,
                           compat.text_engine, compat.dict_mode)
    applog.info("文字列比較エンジン: %s", engine.describe())
    applog.info("包装仕様マスタの読込元: %s（%s）", settings.source_label, settings.db_path)
    reader = build_reader(core, settings)
    out_dir = Path(maint.output_dir) if maint.output_dir else core.paths.output_dir
    maintenance = MaintenanceService(engine, out_dir, maint.preview_rows, maint.max_upload_mb,
                                     maint.duplicate_compare, maint.sessions_max, applog,
                                     maint.duplicate_scope, maint.narrow_mode)
    return AppServices(core, settings, compat, maint, engine, reader, FormStore(), maintenance, rev)


def create_app(core: CoreContext) -> WebApp:
    from .routes import coilmaster_routes, maintenance_routes, page_routes

    web = WebApp(core.loggers["server"])
    web.on_error = lambda method, path, summary: core.record("エラー", False, summary, method=method, path=path)
    register_system_routes(web, core)
    services = build_services(core)
    page_routes.register(web, services)
    coilmaster_routes.register(web, services)
    maintenance_routes.register(web, services)
    web.mount_static("/static", APP_DIR / "static")
    return web


__all__ = ["create_app", "build_services", "AppServices", "APP_ROOT"]
