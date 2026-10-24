"""ログ初期化（基盤仕様書 2.6）。

目的別にファイルを分ける（置き場所・名前の決まりは log_output.py）:
  <ツールID>_<PC>_<日付>.log          … 業務処理（VBA の DebugLog に相当）  logger "app"
  <ツールID>_サーバー_<PC>_<日付>.log  … Web サーバーの起動・停止・終了理由  logger "server"
  <ツールID>_接続監視_<PC>_<日付>.log  … ブラウザー接続監視・自動終了判定    logger "monitor"
  <ツールID>_起動_<PC>_<日付>.log      … 起動入口（start_app / launch_guard） logger "launcher"
  <ツールID>_停止_<PC>_<日付>.log      … stop.bat（process_manager）         logger "stop"
  <ツールID>_記録_<PC>_<日付>.jsonl    … 出来事の記録（LogOutput.events）
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Dict, Iterable, Optional, Union

from .log_output import DATEFMT, FORMAT, LogOutput


def setup_logging(
    output: Union[LogOutput, Path, None],
    names: Iterable[str],
    level: str = "INFO",
    console: bool = False,
) -> Dict[str, logging.Logger]:
    """output に LogOutput を渡す（Path を渡した場合は、そのフォルダーの下にローカルだけで書く）。"""
    if isinstance(output, Path):
        output = LogOutput("coilspec", "", output)
    loggers: Dict[str, logging.Logger] = {}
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
        if output is not None:
            logger.addHandler(output.handler(name))
        if console and sys.stderr is not None:
            ch = logging.StreamHandler(sys.stderr)
            ch.setFormatter(logging.Formatter(FORMAT, DATEFMT))
            logger.addHandler(ch)
        if not logger.handlers:
            logger.addHandler(logging.NullHandler())
        loggers[name] = logger
    return loggers


def output_of(loggers: Dict[str, logging.Logger]) -> Optional[LogOutput]:
    """setup_logging で付けた LogOutput を取り出す（テスト用）。"""
    for lg in loggers.values():
        for h in lg.handlers:
            w = getattr(h, "writer", None)
            if w is not None:
                return getattr(w, "owner", None)
    return None
