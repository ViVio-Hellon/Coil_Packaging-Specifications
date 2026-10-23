"""設定ファイルの更新（マスタ整備画面からの変更用）。

変更前のファイルはユーザー別ローカル領域の backup へ保存してから、
一時ファイル経由で置き換える（途中で失敗しても壊れたファイルを残さない）。
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict


def update_json(path: Path, changes: Dict[str, Any], backup_dir: Path) -> Path:
    with open(path, "r", encoding="utf-8-sig") as fp:
        data = json.load(fp)
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / ("%s_%s%s" % (path.stem, time.strftime("%Y%m%d_%H%M%S"), path.suffix))
    shutil.copy2(str(path), str(backup))
    data.update(changes)
    tmp = path.with_name(path.name + ".tmp%d" % os.getpid())
    with open(tmp, "w", encoding="utf-8") as fp:
        json.dump(data, fp, ensure_ascii=False, indent=2)
        fp.write("\n")
    os.replace(tmp, path)
    return backup
