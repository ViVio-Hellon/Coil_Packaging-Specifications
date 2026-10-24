"""標準ライブラリだけで動く小さな Web フレームワーク。

- ルーティング（/api/x/{id} 形式）
- JSON 応答・静的ファイル配信
- 127.0.0.1 専用の安全策（Host ヘッダー確認、POST の Origin 確認）
"""
from __future__ import annotations

import json
import logging
import os
import re
import socket
import socketserver
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qs, unquote, urlsplit

MAX_BODY = 64 * 1024 * 1024

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
    ".woff2": "font/woff2",
}


class HttpError(Exception):
    def __init__(self, status: int, message: str, code: str = "", extra: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code or "error"
        self.extra = extra or {}


class Request:
    def __init__(self, method: str, raw_path: str, headers: Any, body: bytes, client: Tuple[str, int]):
        parts = urlsplit(raw_path)
        self.method = method
        self.path = unquote(parts.path) or "/"
        self.query = parse_qs(parts.query)
        self.headers = headers
        self.body = body
        self.client = client
        self.params: Dict[str, str] = {}
        self._json: Any = None

    def header(self, name: str, default: str = "") -> str:
        value = self.headers.get(name) if self.headers is not None else None
        return value if value is not None else default

    def json(self) -> Any:
        if self._json is None:
            if not self.body:
                self._json = {}
            else:
                try:
                    self._json = json.loads(self.body.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    raise HttpError(400, "JSONの形式が正しくありません", "bad_json")
        return self._json

    def json_obj(self) -> Dict[str, Any]:
        data = self.json()
        if not isinstance(data, dict):
            raise HttpError(400, "JSONオブジェクトを送信してください", "bad_json")
        return data


class Response:
    def __init__(self, status: int = 200, body: bytes = b"", content_type: str = "application/json; charset=utf-8",
                 headers: Optional[Dict[str, str]] = None):
        self.status = status
        self.body = body
        self.headers: Dict[str, str] = {"Content-Type": content_type}
        if headers:
            self.headers.update(headers)

    @staticmethod
    def json(data: Any, status: int = 200) -> "Response":
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        return Response(status, body, headers={"Cache-Control": "no-store"})

    @staticmethod
    def html(text: str, status: int = 200) -> "Response":
        return Response(status, text.encode("utf-8"), CONTENT_TYPES[".html"], {"Cache-Control": "no-cache"})

    @staticmethod
    def text(text: str, status: int = 200) -> "Response":
        return Response(status, text.encode("utf-8"), CONTENT_TYPES[".txt"])


Handler = Callable[[Request], Response]


class Router:
    def __init__(self) -> None:
        self._routes: List[Tuple[str, "re.Pattern[str]", Handler]] = []

    def add(self, method: str, pattern: str, handler: Handler) -> None:
        regex = "^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", pattern) + "$"
        self._routes.append((method.upper(), re.compile(regex), handler))

    def route(self, method: str, pattern: str) -> Callable[[Handler], Handler]:
        def deco(fn: Handler) -> Handler:
            self.add(method, pattern, fn)
            return fn
        return deco

    def resolve(self, method: str, path: str) -> Tuple[Optional[Handler], Dict[str, str]]:
        allowed: List[str] = []
        for m, rx, h in self._routes:
            mt = rx.match(path)
            if mt:
                if m == method or (method == "HEAD" and m == "GET"):
                    return h, mt.groupdict()
                allowed.append(m)
        if allowed:
            raise HttpError(405, "許可されていないメソッドです", "method_not_allowed")
        return None, {}


class WebApp:
    def __init__(self, logger: logging.Logger):
        self.router = Router()
        self.logger = logger
        self.static_mounts: List[Tuple[str, Path]] = []
        self.allowed_hosts: Set[str] = set()
        self.own_origins: Set[str] = set()
        self.cors_get_paths: Set[str] = set()
        self.on_error = None   # 想定外の例外のとき呼ぶ（method, path, 概要）。出来事の記録に使う

    def mount_static(self, prefix: str, directory: Path) -> None:
        self.static_mounts.append((prefix.rstrip("/") + "/", directory.resolve()))

    def set_bound_port(self, port: int) -> None:
        self.allowed_hosts = {"127.0.0.1:%d" % port, "localhost:%d" % port}
        self.own_origins = {"http://127.0.0.1:%d" % port, "http://localhost:%d" % port}

    # ------------------------------------------------------------------
    def handle(self, req: Request) -> Response:
        try:
            self._check_host(req)
            if req.method == "OPTIONS":
                resp = Response(204, b"", headers={"Allow": "GET, POST, OPTIONS"})
            else:
                if req.method == "POST":
                    self._check_origin(req)
                handler, params = self.router.resolve(req.method, req.path)
                if handler is None:
                    if req.method in ("GET", "HEAD"):
                        resp = self._static(req)
                    else:
                        raise HttpError(404, "見つかりません", "not_found")
                else:
                    req.params = params
                    resp = handler(req)
        except HttpError as exc:
            payload = {"ok": False, "error": exc.message, "code": exc.code}
            payload.update(exc.extra)
            resp = Response.json(payload, exc.status)
        except Exception as exc:  # 想定外の不具合はログへ残し、画面には概要だけ返す
            self.logger.error("要求処理で例外 %s %s\n%s", req.method, req.path, traceback.format_exc())
            if self.on_error is not None:
                try:
                    self.on_error(req.method, req.path, "%s: %s" % (type(exc).__name__, exc))
                except Exception:
                    pass
            resp = Response.json(
                {"ok": False, "error": "サーバー内部エラーが発生しました。ログ（サーバーのログ）を確認してください。",
                 "code": "internal"}, 500)
        if req.path in self.cors_get_paths and req.method in ("GET", "OPTIONS"):
            resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        return resp

    def _check_host(self, req: Request) -> None:
        host = req.header("Host")
        if host and self.allowed_hosts and host.lower() not in self.allowed_hosts:
            raise HttpError(403, "許可されていないホスト名です", "bad_host")

    def _check_origin(self, req: Request) -> None:
        origin = req.header("Origin")
        if origin and self.own_origins and origin not in self.own_origins:
            raise HttpError(403, "許可されていない送信元です", "bad_origin")

    def _static(self, req: Request) -> Response:
        for prefix, directory in self.static_mounts:
            if req.path.startswith(prefix):
                rel = req.path[len(prefix):]
                target = (directory / rel).resolve()
                try:
                    inside = os.path.commonpath([str(target), str(directory)]) == str(directory)
                except ValueError:
                    inside = False
                if not inside or not target.is_file():
                    break
                ctype = CONTENT_TYPES.get(target.suffix.lower(), "application/octet-stream")
                return Response(200, target.read_bytes(), ctype, {"Cache-Control": "no-cache"})
        raise HttpError(404, "見つかりません", "not_found")


class _RequestHandler(BaseHTTPRequestHandler):
    server_version = "LocalApp/1.0"
    sys_version = ""
    protocol_version = "HTTP/1.0"

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_HEAD(self) -> None:
        self._dispatch("HEAD")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_OPTIONS(self) -> None:
        self._dispatch("OPTIONS")

    def _dispatch(self, method: str) -> None:
        webapp: WebApp = self.server.webapp  # type: ignore[attr-defined]
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > MAX_BODY:
            self.send_error(413, "Payload Too Large")
            return
        body = self.rfile.read(length) if length > 0 else b""
        req = Request(method, self.path, self.headers, body, self.client_address)
        resp = webapp.handle(req)
        try:
            self.send_response(resp.status)
            for k, v in resp.headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(resp.body)))
            self.end_headers()
            if method != "HEAD" and resp.body:
                self.wfile.write(resp.body)
        except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
            pass

    def log_message(self, fmt: str, *args: Any) -> None:
        self.server.webapp.logger.debug("%s - %s", self.client_address[0], fmt % args)  # type: ignore[attr-defined]


class AppHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    # Windows の SO_REUSEADDR は同じポートの二重待受けを許してしまうため無効化する
    allow_reuse_address = os.name != "nt"

    def __init__(self, address: Tuple[str, int], webapp: WebApp):
        self.webapp = webapp
        super().__init__(address, _RequestHandler)

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # pragma: no cover
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # HTTPServer.server_bind は getfqdn（逆引き）で遅くなることがあるため使わない
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = int(port)

    def handle_error(self, request: Any, client_address: Any) -> None:
        self.webapp.logger.error("接続処理で例外 %s\n%s", client_address, traceback.format_exc())
