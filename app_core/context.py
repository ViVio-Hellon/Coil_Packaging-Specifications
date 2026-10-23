"""サーバー実行中の共通コンテキスト（基盤側の状態をまとめて業務側へ渡す）。"""
from __future__ import annotations

import logging
import os
import sys
import time
from dataclasses import dataclass, field
from typing import Callable, Dict

from .client_monitor import ClientMonitor
from .config import AppConfig
from .jobs import JobTracker
from .paths import APP_ROOT, RuntimePaths


@dataclass
class CoreContext:
    cfg: AppConfig
    paths: RuntimePaths
    loggers: Dict[str, logging.Logger]
    jobs: JobTracker
    monitor: ClientMonitor
    instance_id: str
    token: str
    request_shutdown: Callable[[str], None]
    port: int = 0
    pid: int = field(default_factory=os.getpid)
    started_at: float = field(default_factory=time.time)
    ready: bool = False
    stage: str = "starting"

    def health(self, full: bool = True) -> dict:
        data = {
            "app_id": self.cfg.app_id,
            "app_name": self.cfg.app_name,
            "version": self.cfg.version,
            "instance_id": self.instance_id,
            "ready": self.ready,
            "stage": self.stage,
        }
        if full:
            data.update({
                "pid": self.pid,
                "port": self.port,
                "started_at": time.strftime("%Y/%m/%d %H:%M:%S", time.localtime(self.started_at)),
                "python": sys.executable,
                "python_version": sys.version.split()[0],
                "app_root": str(APP_ROOT),
                "local_dir": str(self.paths.base),
                "monitor": self.cfg.monitor.to_client(),
            })
        return data
