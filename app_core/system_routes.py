"""基盤共通 API（起動確認・状態・接続監視・停止）。"""
from __future__ import annotations

import json
from typing import Any, Dict

from .context import CoreContext
from .web import HttpError, Request, Response, WebApp

HEALTH_PATH = "/api/health"


def _client_payload(req: Request) -> Dict[str, Any]:
    """sendBeacon（text/plain）でも JSON として受け取る。"""
    try:
        data = json.loads(req.body.decode("utf-8")) if req.body else {}
    except (UnicodeDecodeError, ValueError):
        raise HttpError(400, "JSONの形式が正しくありません", "bad_json")
    if not isinstance(data, dict):
        raise HttpError(400, "JSONオブジェクトを送信してください", "bad_json")
    client_id = str(data.get("client_id") or "").strip()
    if not client_id or len(client_id) > 64:
        raise HttpError(400, "client_id が必要です", "bad_client")
    data["client_id"] = client_id
    return data


def _visibility(data: Dict[str, Any]) -> str:
    return "hidden" if str(data.get("visibility", "")).lower() == "hidden" else "visible"


def register_system_routes(web: WebApp, core: CoreContext) -> None:
    web.cors_get_paths.add(HEALTH_PATH)

    @web.router.route("GET", HEALTH_PATH)
    def health(req: Request) -> Response:
        origin = req.header("Origin")
        own = (not origin) or origin in web.own_origins
        # 他オリジン（待機画面 file:// など）には識別に必要な最小限だけ返す
        return Response.json(core.health(full=own))

    @web.router.route("GET", "/api/status")
    def status(req: Request) -> Response:
        data = core.health(full=True)
        data["monitor_status"] = core.monitor.status()
        data["paths"] = core.paths.describe()
        return Response.json(data)

    @web.router.route("POST", "/api/client/register")
    def client_register(req: Request) -> Response:
        data = _client_payload(req)
        reply = core.monitor.register(
            data["client_id"], str(data.get("page", ""))[:200], _visibility(data), req.header("User-Agent"))
        reply.update({"instance_id": core.instance_id, "monitor": core.cfg.monitor.to_client(),
                      "app_name": core.cfg.app_name, "version": core.cfg.version})
        return Response.json(reply)

    @web.router.route("POST", "/api/client/heartbeat")
    def client_heartbeat(req: Request) -> Response:
        data = _client_payload(req)
        reply = core.monitor.heartbeat(
            data["client_id"], _visibility(data), str(data.get("page", ""))[:200], str(data.get("reason", ""))[:40])
        reply["instance_id"] = core.instance_id
        return Response.json(reply)

    @web.router.route("POST", "/api/client/signal")
    def client_signal(req: Request) -> Response:
        data = _client_payload(req)
        detail = data.get("detail") if isinstance(data.get("detail"), dict) else {}
        reply = core.monitor.signal(
            data["client_id"], str(data.get("event", "")), _visibility(data) if "visibility" in data else "",
            str(data.get("page", ""))[:200], detail)
        reply["instance_id"] = core.instance_id
        return Response.json(reply)

    @web.router.route("POST", "/api/shutdown")
    def shutdown(req: Request) -> Response:
        data = req.json_obj()
        token_ok = bool(data.get("token")) and data.get("token") == core.token
        # 画面からの停止は同一オリジン＋確認フラグ付きのみ受け付ける
        ui_ok = req.header("Origin") in web.own_origins and data.get("confirm") is True
        if not (token_ok or ui_ok):
            raise HttpError(403, "停止要求を受け付けられません", "forbidden")
        jobs = core.jobs.snapshot()
        if jobs and not data.get("force"):
            raise HttpError(409, "処理を実行中のため停止できません", "jobs_running", {"jobs": jobs})
        reason = str(data.get("reason") or ("stop.bat" if token_ok else "画面からの停止"))[:100]
        core.request_shutdown(reason)
        return Response.json({"ok": True, "message": "停止します"})
