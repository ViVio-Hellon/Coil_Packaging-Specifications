"""Python キャッシュ（__pycache__）をユーザー別ローカル領域へ向ける。

アプリ本体が共有フォルダーにあっても、共有側へ .pyc を作らないための処理。
呼び出し側は、このモジュールを import する前に
``sys.dont_write_bytecode = True`` を設定しておくこと。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Optional


def _read_app_id(app_root: Path) -> Optional[str]:
    cfg_dir = Path(os.environ.get("APP_CONFIG_DIR") or (app_root / "config"))
    try:
        with open(cfg_dir / "app_config.json", "r", encoding="utf-8-sig") as fp:
            app_id = json.load(fp).get("app_id")
    except (OSError, ValueError):
        return None
    if isinstance(app_id, str) and app_id.strip():
        return app_id.strip()
    return None


def local_base_for(app_id: str) -> Path:
    override = os.environ.get("APP_LOCAL_BASE")
    if override:
        return Path(override)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / app_id
    return Path.home() / ".local" / "share" / app_id


def setup_pycache(app_root: Path) -> Optional[Path]:
    """pycache の保存先を設定する。設定できない場合はキャッシュを書かない。"""
    app_id = _read_app_id(app_root)
    if not app_id:
        sys.dont_write_bytecode = True
        return None
    prefix = local_base_for(app_id) / "pycache"
    try:
        prefix.mkdir(parents=True, exist_ok=True)
    except OSError:
        sys.dont_write_bytecode = True
        return None
    sys.pycache_prefix = str(prefix)
    os.environ["PYTHONPYCACHEPREFIX"] = str(prefix)
    sys.dont_write_bytecode = False
    return prefix
