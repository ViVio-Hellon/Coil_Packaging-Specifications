"""起動中インスタンス情報（runtime/instance.json）と HTTP 応答確認。"""
from __future__ import annotations

import json
import os
import socket
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .paths import RuntimePaths
from .winapi import IS_WINDOWS

# 社内PCのプロキシ設定（環境変数・レジストリ）を 127.0.0.1 宛てに使わない
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def write_json_atomic(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp%d" % os.getpid())
    with open(tmp, "w", encoding="utf-8") as fp:
        json.dump(data, fp, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def read_instance_info(paths: RuntimePaths) -> Optional[Dict[str, Any]]:
    try:
        with open(paths.instance_file, "r", encoding="utf-8") as fp:
            data = json.load(fp)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_instance_info(paths: RuntimePaths, info: Dict[str, Any]) -> None:
    write_json_atomic(paths.instance_file, info)


def remove_instance_info(paths: RuntimePaths, only_pid: Optional[int] = None) -> bool:
    """instance.json を削除する。only_pid 指定時は、その PID の記録だけ削除する。"""
    if only_pid is not None:
        info = read_instance_info(paths)
        if info is not None and info.get("pid") != only_pid:
            return False
    try:
        paths.instance_file.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return False


def http_json(
    url: str,
    payload: Optional[Dict[str, Any]] = None,
    timeout: float = 1.5,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, Dict[str, Any]]:
    data = None
    hdrs = {"Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST" if data is not None else "GET")
    try:
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            body = resp.read()
            status = resp.status
    except urllib.error.HTTPError as exc:
        body = exc.read()
        status = exc.code
    try:
        parsed = json.loads(body.decode("utf-8")) if body else {}
    except ValueError:
        parsed = {}
    return status, parsed if isinstance(parsed, dict) else {}


def probe_health(base_url: str, timeout: float = 1.0) -> Optional[Dict[str, Any]]:
    """起動確認API。応答が無い・JSON でない場合は None。"""
    try:
        status, data = http_json(base_url.rstrip("/") + "/api/health", timeout=timeout)
    except (OSError, ValueError):
        return None
    if status != 200 or "app_id" not in data:
        return None
    return data


def port_is_free(host: str, port: int) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if IS_WINDOWS and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # pragma: no cover
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def base_url(host: str, port: int) -> str:
    return "http://%s:%d/" % ("127.0.0.1" if host == "localhost" else host, port)
