"""待機画面（loading.html）へ起動段階を伝える状態ファイル。

待機画面は file:// で開かれるため fetch で読めない。そこで
runtime/launch_status.js を <script> で再読込する方式を取る。
文字化けを避けるため JSON は ASCII（\\uXXXX）で書き出す。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

STAGES = {
    "env": "実行環境を確認中",
    "prepare": "アプリを準備中",
    "connect": "接続を確認中",
    "ready": "起動完了",
}


class LaunchStatus:
    def __init__(self, path: Optional[Path], app_name: str, log_dir: str):
        self.path = path
        self.app_name = app_name
        self.log_dir = log_dir
        self.seq = int(time.time() * 1000) % 1_000_000_000

    def update(self, stage: str, state: str = "running", url: str = "", message: str = "",
               detail: str = "", extra: Optional[Dict[str, Any]] = None) -> None:
        if self.path is None:
            return
        self.seq += 1
        data: Dict[str, Any] = {
            "seq": self.seq,
            "stage": stage,
            "label": STAGES.get(stage, stage),
            "state": state,            # running / ready / error
            "url": url,
            "message": message,
            "detail": detail,
            "app_name": self.app_name,
            "log_dir": self.log_dir,
            "updated_at": time.strftime("%Y/%m/%d %H:%M:%S"),
            "writer": "python",
        }
        if extra:
            data.update(extra)
        text = "window.__launchStatus && window.__launchStatus(%s);\n" % json.dumps(data, ensure_ascii=True)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp%d" % os.getpid())
            with open(tmp, "w", encoding="ascii") as fp:
                fp.write(text)
            os.replace(tmp, self.path)
        except OSError:
            pass  # 待機表示の更新失敗で起動自体は止めない
