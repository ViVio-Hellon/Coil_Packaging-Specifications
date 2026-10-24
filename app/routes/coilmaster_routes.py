"""包装仕様表示画面の API。

画面（ブラウザー）は表示と入力だけを担当し、判定・抽出・詳細値の決定は
すべてサーバー側の CoilMasterForm（VBA の UserForm 相当）で行う。
"""
from __future__ import annotations

import time

from app_core.web import HttpError, Request, Response, WebApp
from app_core.winapi import set_clipboard_text, shell_open

from ..services.coilmaster_service import CoilMasterForm, VbaError


def _runtime_error(exc: VbaError) -> HttpError:
    return HttpError(422, exc.description, "form_error", {"number": exc.number})


def register(web: WebApp, services) -> None:
    core = services.core
    forms = services.forms
    applog = core.loggers["app"]

    def _record_load(form: CoilMasterForm, refresh: bool) -> None:
        """実際に DB を読んだとき・読めなかったときだけ記録する（一時保存を使ったときは記録しない）。"""
        hit = bool(getattr(form.reader, "last_hit", False))
        errors = [m for m in form.messages if m.kind == "critical"]
        if hit and not errors:
            return
        t = form.table
        core.record("マスタ読込", not errors, errors[0].text.splitlines()[0] if errors else "",
                    source=getattr(form.settings, "source_label", ""), path=form.settings.db_path,
                    table=form.settings.table_name, refresh=refresh,
                    rows=len(t.rows) if t else None, fields=len(t.field_names) if t else None,
                    read_ms=t.read_ms if t else None, warnings=form.warnings or None,
                    messages=[m.title for m in form.messages] or None)

    def get_form(req: Request) -> CoilMasterForm:
        form = forms.get(req.params["form_id"])
        if form is None:
            raise HttpError(404, "画面の状態が見つかりません（サーバーの再起動などで破棄されました）",
                            "form_not_found")
        return form

    @web.router.route("POST", "/api/coilmaster/open")
    def open_form(req: Request) -> Response:
        """UserForm_Initialize（一時保存が古い・マスタが更新された・［最新に更新］のときは DB から読む）。"""
        body = req.json_obj()
        services.refresh_settings()
        form = CoilMasterForm(services.settings, services.reader, services.engine, applog)
        refresh = bool(body.get("refresh"))
        with core.jobs.track("包装仕様マスタ読込"):
            form.initialize(force=refresh)
        forms.add(form)
        _record_load(form, refresh)
        data = form.state(include_messages=True)
        data["ok"] = True
        return Response.json(data)

    @web.router.route("GET", "/api/coilmaster/{form_id}/state")
    def form_state(req: Request) -> Response:
        form = get_form(req)
        with form.lock:
            data = form.state()
        data["ok"] = True
        return Response.json(data)

    @web.router.route("GET", "/api/coilmaster/{form_id}/freshness")
    def freshness(req: Request) -> Response:
        """画面のデータが古くなっていないか（他の PC での更新・日付の変化・設定の変更）。

        ファイルの状態を見るだけで DB は開かない（ロックを取らない）ので、頻繁に呼んでも書き込み側の邪魔をしない。"""
        form = get_form(req)
        services.refresh_settings()
        with form.lock:
            table = form.table
            loaded_path = form.loaded_path
            loaded_at = form.loaded_at
            settings_changed = form.loaded_settings is not None and form.loaded_settings != form.settings_key()
        master_changed = None
        if table is not None:
            master_changed = services.reader.is_changed(loaded_path, table.signature)
        today = time.strftime("%Y/%m/%d")
        return Response.json({"ok": True, "loaded_at": loaded_at, "today": today,
                              "master_changed": master_changed,
                              "date_changed": bool(loaded_at) and loaded_at[:10] != today,
                              "settings_changed": settings_changed})

    @web.router.route("POST", "/api/coilmaster/{form_id}/filter")
    def filter_lb1(req: Request) -> Response:
        """txSearch の Change → FilterLB1"""
        body = req.json_obj()
        keyword = body.get("keyword", "")
        if not isinstance(keyword, str) or len(keyword) > 1000:
            raise HttpError(400, "検索文字列が正しくありません", "bad_keyword")
        form = get_form(req)
        with form.lock:
            try:
                form.filter_lb1(keyword)
            except VbaError as exc:
                raise _runtime_error(exc)
            return Response.json({"ok": True, "search_text": form.search_text, "total": len(form.data),
                                  "lb1": [r.columns for r in form.lb1], "lb1_index": form.lb1_index})

    @web.router.route("POST", "/api/coilmaster/{form_id}/select")
    def select(req: Request) -> Response:
        """lbCoil / lbCoilFilter の Change → OnListChange"""
        body = req.json_obj()
        lb = str(body.get("lb", ""))
        index = body.get("index")
        if lb not in ("1", "2") or not isinstance(index, int) or isinstance(index, bool):
            raise HttpError(400, "選択内容が正しくありません", "bad_select")
        form = get_form(req)
        with form.lock:
            try:
                changed = form.on_list_change(lb, index)
            except VbaError as exc:
                raise _runtime_error(exc)
            return Response.json({"ok": True, "changed": changed, "captions": form.captions,
                                  "summary": form.summary, "lb1_index": form.lb1_index,
                                  "lb2_index": form.lb2_index})

    @web.router.route("POST", "/api/coilmaster/{form_id}/url-click")
    def url_click(req: Request) -> Response:
        """包装仕様書№ラベルのクリック → OnLabel88Click"""
        form = get_form(req)
        with form.lock:
            try:
                text, url = form.on_url_click()
            except VbaError as exc:
                raise _runtime_error(exc)
        return Response.json({"ok": True, "copy_text": text, "url": url})

    @web.router.route("POST", "/api/coilmaster/{form_id}/close")
    def close(req: Request) -> Response:
        removed = forms.remove(req.params["form_id"])
        return Response.json({"ok": True, "removed": removed})

    @web.router.route("POST", "/api/system/clipboard")
    def clipboard(req: Request) -> Response:
        """ブラウザーでのコピーに失敗した場合の最終手段（同じ PC 上のサーバーで設定）。"""
        body = req.json_obj()
        text = body.get("text", "")
        if not isinstance(text, str) or len(text) > 10000:
            raise HttpError(400, "文字列が正しくありません", "bad_text")
        ok = set_clipboard_text(text)
        applog.info("[CopyToClipboard] サーバー側コピー %s", "成功" if ok else "失敗")
        return Response.json({"ok": ok})

    @web.router.route("POST", "/api/system/open-target-url")
    def open_target(req: Request) -> Response:
        """ブラウザーのポップアップ制限で開けない場合、既定ブラウザーで開く（VBA と同じ方式）。"""
        ok = shell_open(services.settings.target_url)
        applog.info("[OnLabel88Click] サーバー側で URL を開く %s", "成功" if ok else "失敗")
        return Response.json({"ok": ok})
