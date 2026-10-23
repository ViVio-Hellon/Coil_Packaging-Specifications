"""ログ初期化（基盤仕様書 2.6）。

目的別にファイルを分ける:
  launcher.log … 起動入口（start_app / launch_guard）
  server.log   … Webサーバーの起動・停止・終了理由
  monitor.log  … ブラウザー接続監視・自動終了判定
  app.log      … 業務処理（VBA の DebugLog に相当）
"""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Dict, Iterable, Optional

LOG_FILES = {
    "launcher": "launcher.log",
    "server": "server.log",
    "monitor": "monitor.log",
    "app": "app.log",
}
FORMAT = "%(asctime)s | %(levelname)-5s | pid=%(process)d | %(name)s | %(message)s"
DATEFMT = "%Y/%m/%d %H:%M:%S"


def setup_logging(
    logs_dir: Optional[Path],
    names: Iterable[str],
    level: str = "INFO",
    max_bytes: int = 1_048_576,
    backup_count: int = 5,
    console: bool = False,
) -> Dict[str, logging.Logger]:
    loggers: Dict[str, logging.Logger] = {}
    formatter = logging.Formatter(FORMAT, DATEFMT)
    lvl = getattr(logging, str(level).upper(), logging.INFO)
    for name in names:
        logger = logging.getLogger(name)
        logger.setLevel(lvl)
        logger.propagate = False
        for h in list(logger.handlers):
            logger.removeHandler(h)
            try:
                h.close()
            except Exception:  # pragma: no cover
                pass
        if logs_dir is not None:
            logs_dir.mkdir(parents=True, exist_ok=True)
            fh = RotatingFileHandler(
                str(logs_dir / LOG_FILES.get(name, name + ".log")),
                maxBytes=max_bytes,
                backupCount=backup_count,
                encoding="utf-8",
                delay=True,
            )
            fh.setFormatter(formatter)
            logger.addHandler(fh)
        if console and sys.stderr is not None:
            ch = logging.StreamHandler(sys.stderr)
            ch.setFormatter(formatter)
            logger.addHandler(ch)
        if not logger.handlers:
            logger.addHandler(logging.NullHandler())
        loggers[name] = logger
    return loggers
