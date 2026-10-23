"""マスタ整備画面の API（CSV 取込・整備処理・サーバー側保存）。"""
from __future__ import annotations

import base64
import binascii

from app_core.web import HttpError, Request, Response, WebApp
from app_core.winapi import shell_open


def register(web: WebApp, services) -> None:
    core = services.core
    svc = services.maintenance

    def get_session(req: Request):
        s = svc.get(req.params["sheet_id"])
        if s is None:
            raise HttpError(404, "取込データが見つかりません。もう一度ファイルを取り込んでください。", "sheet_not_found")
        return s

    def preview_limit(req: Request) -> int:
        try:
            return max(1, min(2000, int(req.query.get("limit", [svc.preview_rows])[0])))
        except ValueError:
            return svc.preview_rows

    @web.router.route("POST", "/api/maintenance/load")
    def load(req: Request) -> Response:
        body = req.json_obj()
        name = str(body.get("filename") or "sheet.csv")[:200]
        if not name.lower().endswith((".csv", ".txt")):
            raise HttpError(400, "CSV ファイル（.csv）を指定してください", "bad_file")
        try:
            data = base64.b64decode(str(body.get("data_b64", "")), validate=True)
        except (binascii.Error, ValueError):
            raise HttpError(400, "ファイルの送信内容が正しくありません", "bad_data")
        with core.jobs.track("マスタ整備 取込"):
            try:
                session = svc.load(name, data)
            except ValueError as exc:
                raise HttpError(400, str(exc), "bad_file")
        return Response.json({"ok": True, "info": session.info(), "preview": session.preview(0, svc.preview_rows)})

    @web.router.route("POST", "/api/maintenance/{sheet_id}/run")
    def run(req: Request) -> Response:
        body = req.json_obj()
        op = str(body.get("op", ""))
        if op not in ("delete_rows", "clean93"):
            raise HttpError(400, "処理名が正しくありません", "bad_op")
        session = get_session(req)
        with session.lock, core.jobs.track("マスタ整備 " + op):
            result = svc.run(session, op)
            return Response.json({"ok": True, "op": op, "message": result.message,
                                  "exited_early": result.exited_early, "details": result.details,
                                  "info": session.info(), "preview": session.preview(0, svc.preview_rows)})

    @web.router.route("POST", "/api/maintenance/{sheet_id}/reset")
    def reset(req: Request) -> Response:
        session = get_session(req)
        with session.lock:
            session.reset()
            return Response.json({"ok": True, "info": session.info(),
                                  "preview": session.preview(0, svc.preview_rows)})

    @web.router.route("GET", "/api/maintenance/{sheet_id}/preview")
    def preview(req: Request) -> Response:
        session = get_session(req)
        try:
            offset = max(0, int(req.query.get("offset", ["0"])[0]))
        except ValueError:
            offset = 0
        with session.lock:
            return Response.json({"ok": True, "preview": session.preview(offset, preview_limit(req))})

    @web.router.route("POST", "/api/maintenance/{sheet_id}/save")
    def save(req: Request) -> Response:
        session = get_session(req)
        with session.lock, core.jobs.track("マスタ整備 保存"):
            try:
                result = svc.save(session)
            except OSError as exc:
                raise HttpError(500, "保存できませんでした: %s" % exc, "save_failed")
        result["ok"] = True
        return Response.json(result)

    @web.router.route("POST", "/api/maintenance/open-folder")
    def open_folder(req: Request) -> Response:
        svc.output_dir.mkdir(parents=True, exist_ok=True)
        ok = shell_open(str(svc.output_dir))
        return Response.json({"ok": ok, "folder": str(svc.output_dir)})

    @web.router.route("GET", "/api/maintenance/settings")
    def settings(req: Request) -> Response:
        return Response.json({"ok": True, "output_dir": str(svc.output_dir), "engine": services.engine.describe(),
                              "duplicate_compare": svc.duplicate_compare, "max_upload_mb":
                              svc.max_upload_bytes // 1024 // 1024})
