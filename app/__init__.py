"""コイル包装仕様表示 Web アプリ（業務機能）。

起動・監視などの基盤（app_core）とは分離し、ここでは
画面・API・業務ロジック・データアクセスを組み立てるだけにする。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app_core.context import CoreContext
from app_core.paths import APP_ROOT
from app_core.system_routes import register_system_routes
from app_core.web import WebApp

from .repositories.access_repository import AccessTableReader, CachedReader, DumpFileReader
from .services.coilmaster_service import FormStore
from .services.maintenance_service import MaintenanceService
from .services.vba_compat import TextEngine, create_engine
from .settings import (CoilMasterSettings, MaintenanceSettings, VbaCompatSettings,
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


def build_services(core: CoreContext) -> AppServices:
    settings = load_coilmaster_settings()
    compat = load_vba_compat_settings()
    maint = load_maintenance_settings()
    applog = core.loggers["app"]
    engine = create_engine(compat.locale, compat.instr_mode, compat.strconv_mode, compat.trim_chars,
                           compat.text_engine, compat.dict_mode)
    applog.info("文字列比較エンジン: %s", engine.describe())
    if settings.data_source == "dump_file":
        applog.warning("data_source=dump_file（開発・デモ用データ）: %s", settings.dump_file)
        reader: object = DumpFileReader(settings.dump_file, applog)
    else:
        reader = AccessTableReader(core.paths.work, settings.cscript_paths, settings.cscript_timeout_sec,
                                   settings.provider, applog)
    reader = CachedReader(reader, settings.data_cache_minutes * 60, applog)
    out_dir = Path(maint.output_dir) if maint.output_dir else core.paths.output_dir
    maintenance = MaintenanceService(engine, out_dir, maint.preview_rows, maint.max_upload_mb,
                                     maint.duplicate_compare, maint.sessions_max, applog,
                                     maint.duplicate_scope, maint.narrow_mode)
    return AppServices(core, settings, compat, maint, engine, reader, FormStore(), maintenance)


def create_app(core: CoreContext) -> WebApp:
    from .routes import coilmaster_routes, maintenance_routes, page_routes

    web = WebApp(core.loggers["server"])
    register_system_routes(web, core)
    services = build_services(core)
    page_routes.register(web, services)
    coilmaster_routes.register(web, services)
    maintenance_routes.register(web, services)
    web.mount_static("/static", APP_DIR / "static")
    return web


__all__ = ["create_app", "build_services", "AppServices", "APP_ROOT"]
