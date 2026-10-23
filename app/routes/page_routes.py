"""画面（HTML）の配信。"""
from __future__ import annotations

import html
import json
from pathlib import Path

from app_core.web import Request, Response, WebApp

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates"


def render(name: str, **values: str) -> str:
    text = (TEMPLATE_DIR / name).read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", html.escape(value, quote=True))
    return text


def register(web: WebApp, services) -> None:
    core = services.core

    def common() -> dict:
        boot = {"app_name": core.cfg.app_name, "version": core.cfg.version,
                "monitor": core.cfg.monitor.to_client()}
        return {"app_name": core.cfg.app_name, "version": core.cfg.version,
                "boot_json": json.dumps(boot, ensure_ascii=True)}

    @web.router.route("GET", "/")
    def index(req: Request) -> Response:
        return Response.html(render("coilmaster.html", **common()))

    @web.router.route("GET", "/maintenance")
    def maintenance(req: Request) -> Response:
        return Response.html(render("maintenance.html", **common()))

    @web.router.route("GET", "/system")
    def system(req: Request) -> Response:
        return Response.html(render("system.html", **common()))
