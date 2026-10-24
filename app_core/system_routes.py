"""基盤共通 API（起動確認・状態・接続監視・停止）。"""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Dict, List

from .context import CoreContext
from .log_output import read_text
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

    # ------------------------------------------------------------------ ログ（状態画面で見る・探す）
    def _output():
        if core.log_output is None:
            raise HttpError(503, "ログの出力が準備されていません", "no_log_output")
        return core.log_output

    def _file_id(path: str) -> str:
        return hashlib.sha1(path.encode("utf-8")).hexdigest()[:16]

    def _files(all_pc: bool) -> List[Dict[str, Any]]:
        out = []
        for f in _output().dest.list_files(include_legacy=True):
            if not all_pc and not f["own_pc"]:
                continue
            g = dict(f)
            g["id"] = _file_id(f["path"])
            g["updated"] = time.strftime("%Y/%m/%d %H:%M:%S", time.localtime(f["mtime"]))
            out.append(g)
        return out

    def _flag(req: Request, key: str) -> bool:
        return req.query.get(key, ["0"])[0] in ("1", "true")

    @web.router.route("GET", "/api/system/logs")
    def logs_list(req: Request) -> Response:
        out = _output()
        out.flush(1.0)
        files = _files(_flag(req, "all_pc"))
        for f in files:
            f.pop("path", None)     # 画面には名前と場所の種類だけ渡す（読むときは id で指定）
        return Response.json({"ok": True, "status": out.status(), "files": files})

    @web.router.route("GET", "/api/system/logs/view")
    def logs_view(req: Request) -> Response:
        """1 つのファイルの末尾を表示（q で絞り込み）。一覧にある自分のツールのファイルだけ。"""
        fid = req.query.get("id", [""])[0]
        q = req.query.get("q", [""])[0].strip()
        try:
            limit = max(10, min(5000, int(req.query.get("lines", ["500"])[0])))
        except ValueError:
            limit = 500
        _output().flush(1.0)
        f = next((x for x in _files(True) if x["id"] == fid), None)
        if f is None:
            raise HttpError(404, "ログが見つかりません（一覧を更新してください）", "log_not_found")
        try:
            lines = read_text(f["path"]).splitlines()
        except OSError as exc:
            raise HttpError(502, "ログを読めません: %s" % exc, "log_read_failed")
        if q:
            ql = q.lower()
            lines = [x for x in lines if ql in x.lower()]
        total = len(lines)
        return Response.json({"ok": True, "name": f["name"], "where": f["where"], "total": total,
                              "truncated": total > limit, "lines": lines[-limit:]})

    @web.router.route("GET", "/api/system/logs/search")
    def logs_search(req: Request) -> Response:
        """この端末のログ（前の場所のログを含む）から文字を探す。新しいファイルから最大 300 件。"""
        q = req.query.get("q", [""])[0].strip()
        if not q or len(q) > 200:
            raise HttpError(400, "探す文字を入力してください", "bad_query")
        try:
            days = max(1, min(400, int(req.query.get("days", ["7"])[0])))
        except ValueError:
            days = 7
        _output().flush(1.0)
        since = time.time() - days * 86400
        ql = q.lower()
        hits: List[Dict[str, str]] = []
        for f in _files(_flag(req, "all_pc")):
            if f["mtime"] < since:
                continue
            try:
                lines = read_text(f["path"]).splitlines()
            except OSError:
                continue
            for line in reversed(lines):
                if ql in line.lower():
                    hits.append({"file": f["name"], "id": f["id"], "where": f["where"], "line": line})
                    if len(hits) >= 300:
                        break
            if len(hits) >= 300:
                break
        return Response.json({"ok": True, "q": q, "hits": hits, "truncated": len(hits) >= 300})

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
