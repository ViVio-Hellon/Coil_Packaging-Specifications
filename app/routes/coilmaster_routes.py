"""コイル包装仕様マスタ画面の API。

画面（ブラウザー）は表示と入力だけを担当し、判定・抽出・詳細値の決定は
すべてサーバー側の CoilMasterForm（VBA の UserForm 相当）で行う。
"""
from __future__ import annotations

from app_core.web import HttpError, Request, Response, WebApp
from app_core.winapi import set_clipboard_text, shell_open

from ..services.coilmaster_service import CoilMasterForm, VbaError


def runtime_error_text(number: int, description: str) -> str:
    """VBA の実行時エラー表示と同じ形（負の番号は 16 進も併記）。"""
    num = "%d (%08X)" % (number, number & 0xFFFFFFFF) if number < 0 else str(number)
    return "実行時エラー '%s':\n\n%s" % (num, description)


def _runtime_error(exc: VbaError) -> HttpError:
    return HttpError(422, runtime_error_text(exc.number, exc.description), "vba_runtime_error",
                     {"number": exc.number, "description": exc.description})


def register(web: WebApp, services) -> None:
    core = services.core
    forms = services.forms
    applog = core.loggers["app"]

    def get_form(req: Request) -> CoilMasterForm:
        form = forms.get(req.params["form_id"])
        if form is None:
            raise HttpError(404, "画面の状態が見つかりません（サーバーの再起動などで破棄されました）",
                            "form_not_found")
        return form

    @web.router.route("POST", "/api/coilmaster/open")
    def open_form(req: Request) -> Response:
        """UserForm_Initialize（開くたびに Access から最新を読み込む）。"""
        form = CoilMasterForm(services.settings, services.reader, services.engine, applog)
        with core.jobs.track("包装仕様マスタ読込"):
            form.initialize()
        forms.add(form)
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
            return Response.json({"ok": True, "seq": body.get("seq"), "search_text": form.search_text or "",
                                  "lb1": [r.columns for r in (form.lb1 or [])], "lb1_index": form.lb1_index})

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
            return Response.json({"ok": True, "seq": body.get("seq"), "changed": changed,
                                  "captions": form.captions, "lb1_index": form.lb1_index,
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
