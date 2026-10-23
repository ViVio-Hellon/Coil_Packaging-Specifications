"""マスタ整備画面の API（CSV 取込・整備処理・サーバー側保存）。"""
from __future__ import annotations

import base64
import binascii
import os
import re
import threading

from app_core.config import config_dir

from app_core.web import HttpError, Request, Response, WebApp
from app_core.winapi import shell_open

from ..repositories.access_repository import AccessReadError
from ..repositories.settings_repository import update_json

_BAD_PATH_CHARS = re.compile(r'[<>"|?*\x00-\x1f]')


def _exists_with_timeout(path: str, timeout: float = 3.0):
    """共有フォルダーが応答しない場合に待ち続けないよう、時間を区切って存在確認する。"""
    result = {}

    def run():
        result["v"] = os.path.exists(path)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout)
    return result.get("v")  # None = 時間内に応答なし


def _validate_db_path(body) -> tuple:
    folder = body.get("db_folder")
    name = body.get("db_file")
    if not isinstance(folder, str) or not isinstance(name, str):
        raise HttpError(400, "フォルダーとファイル名を入力してください", "bad_path")
    folder = folder.strip()
    name = name.strip()
    if not folder or not name:
        raise HttpError(400, "フォルダーとファイル名を入力してください", "bad_path")
    if len(folder) > 500 or len(name) > 200 or _BAD_PATH_CHARS.search(folder) or _BAD_PATH_CHARS.search(name):
        raise HttpError(400, "パスに使えない文字が含まれています", "bad_path")
    if "\\" in name.replace("/", "\\") or ":" in name:
        raise HttpError(400, "ファイル名にフォルダーを含めないでください", "bad_path")
    if not name.lower().endswith((".accdb", ".mdb")):
        raise HttpError(400, "ファイル名は .accdb（または .mdb）を指定してください", "bad_path")
    if not folder.endswith(("\\", "/")):
        folder += "\\"     # VBA と同じく「フォルダー & ファイル名」で連結するため末尾に区切りを付ける
    return folder, name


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

    @web.router.route("GET", "/api/maintenance/{sheet_id}/info")
    def info(req: Request) -> Response:
        session = get_session(req)
        with session.lock:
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

    # ------------------------------------------------------------------ 包装仕様表示で使うパス
    cm = services.settings   # 包装仕様表示の設定（保存後は次に開く画面から反映）
    applog = core.loggers["app"]

    def path_info():
        return {"ok": True, "db_folder": cm.db_folder, "db_file": cm.db_file,
                "db_path": cm.db_path, "table_name": cm.table_name,
                "data_source": cm.data_source}

    @web.router.route("GET", "/api/maintenance/db-path")
    def get_db_path(req: Request) -> Response:
        return Response.json(path_info())

    @web.router.route("POST", "/api/maintenance/db-path/test")
    def test_db_path(req: Request) -> Response:
        folder, name = _validate_db_path(req.json_obj())
        path = folder + name
        exists = _exists_with_timeout(path)
        result = {"ok": True, "db_path": path, "exists": exists, "data_source": cm.data_source}
        if exists is False:
            result.update(connected=False, error="ファイルが見つかりません（またはフォルダーにアクセスできません）")
            return Response.json(result)
        with core.jobs.track("パスの接続確認"):
            try:
                t = services.reader.read_table(path, cm.table_name, force=True)
                result.update(connected=True, rows=len(t.rows), fields=len(t.field_names), read_ms=t.read_ms,
                              warnings=t.warnings)
            except AccessReadError as exc:
                result.update(connected=False, error="Err=%s / %s" % (exc.number, exc.description))
        applog.info("[パス設定] 接続確認 %s → %s", path, "OK" if result.get("connected") else result.get("error"))
        return Response.json(result)

    @web.router.route("POST", "/api/maintenance/db-path")
    def save_db_path(req: Request) -> Response:
        folder, name = _validate_db_path(req.json_obj())
        before = cm.db_path
        try:
            backup = update_json(config_dir() / "coilmaster.json", {"db_folder": folder, "db_file": name},
                                 core.paths.backup)
        except OSError as exc:
            raise HttpError(500, "設定ファイルに保存できませんでした（書き込み権限を確認してください）: %s" % exc,
                            "save_failed")
        cm.db_folder = folder
        cm.db_file = name
        applog.info("[パス設定] 変更 %s → %s（変更前の設定: %s）", before, cm.db_path, backup)
        data = path_info()
        data.update(before=before, backup=str(backup))
        return Response.json(data)

    # ------------------------------------------------------------------ 右一覧（よく使う包装仕様書№）
    def split_nos(text: str):
        return [t.strip() for t in re.split(r"[,\s、，]+", text) if t.strip()]

    @web.router.route("GET", "/api/maintenance/filter-nos")
    def get_filter_nos(req: Request) -> Response:
        return Response.json({"ok": True, "nos": split_nos(cm.filter_nos)})

    @web.router.route("POST", "/api/maintenance/filter-nos/check")
    def check_filter_nos(req: Request) -> Response:
        """指定した№が今のデータにあるか確認する（右一覧に出るかどうか）。"""
        body = req.json_obj()
        nos = split_nos(str(body.get("text", "")))
        with core.jobs.track("指定№の確認"):
            try:
                t = services.reader.read_table(cm.db_path, cm.table_name)
            except AccessReadError as exc:
                raise HttpError(502, "データを読み込めません: %s（Err=%s）" % (exc.description, exc.number), "read_failed")
        try:
            ci = [services.engine.compare(f, "包装仕様書№") for f in t.field_names].index(0)
            cn = [services.engine.compare(f, "納入先名") for f in t.field_names].index(0)
        except ValueError:
            raise HttpError(422, "包装仕様マスタに「包装仕様書№」または「納入先名」の項目がありません", "no_field")
        result = []
        for no in nos:
            hit = next((r for r in t.rows if services.engine.compare(services.engine.trim(r[ci] or ""), no) == 0), None)
            result.append({"no": no, "found": hit is not None, "nyu": (hit[cn] or "") if hit else ""})
        return Response.json({"ok": True, "items": result})

    @web.router.route("POST", "/api/maintenance/filter-nos")
    def save_filter_nos(req: Request) -> Response:
        nos = split_nos(str(req.json_obj().get("text", "")))
        if not nos:
            raise HttpError(400, "包装仕様書№を 1 つ以上入力してください", "empty")
        if len(nos) > 500 or any(len(n) > 40 or "," in n for n in nos):
            raise HttpError(400, "包装仕様書№の指定が正しくありません", "bad_nos")
        text = ",".join(nos)
        try:
            backup = update_json(config_dir() / "coilmaster.json", {"filter_nos": text}, core.paths.backup)
        except OSError as exc:
            raise HttpError(500, "設定ファイルに保存できませんでした（書き込み権限を確認してください）: %s" % exc,
                            "save_failed")
        cm.filter_nos = text
        applog.info("[指定№] 変更 %d 件（変更前の設定: %s）", len(nos), backup)
        return Response.json({"ok": True, "nos": nos, "backup": str(backup)})

    @web.router.route("GET", "/api/maintenance/settings")
    def settings(req: Request) -> Response:
        return Response.json({"ok": True, "output_dir": str(svc.output_dir), "engine": services.engine.describe(),
                              "duplicate_compare": svc.duplicate_compare, "duplicate_scope": svc.duplicate_scope,
                              "narrow_mode": svc.narrow_mode,
                              "max_upload_mb": svc.max_upload_bytes // 1024 // 1024})
