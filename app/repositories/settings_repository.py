"""設定ファイルの更新（マスタ整備画面からの変更用）。

変更前のファイルはユーザー別ローカル領域の backup へ保存してから、
一時ファイル経由で置き換える（途中で失敗しても壊れたファイルを残さない）。
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional


class ConfigConflict(Exception):
    """画面に表示した後に、他の人（他の PC・別の画面）が同じ項目を先に変更していた。"""

    def __init__(self, keys):
        super().__init__(", ".join(keys))
        self.keys = list(keys)


class ConfigBusy(Exception):
    """他の PC が同時に設定を保存している。"""


def revision_of(raw: bytes) -> str:
    return hashlib.sha1(raw).hexdigest()[:16]


class _FileLock:
    """設定ファイルの保存を 1 人ずつにする（共有フォルダーで同時に保存されたときの取りこぼし防止）。

    ロックファイルを排他作成する方式（OS やネットワークの種類に依存しない）。
    保存は一瞬で終わるため、一定時間より古いロックファイルは異常終了の残りとみなして消す。"""

    def __init__(self, path: Path, wait_sec: float = 5.0, stale_sec: float = 30.0):
        self.path = path.with_name(path.name + ".lock")
        self.wait_sec = wait_sec
        self.stale_sec = stale_sec
        self.fd = None

    def __enter__(self):
        deadline = time.monotonic() + self.wait_sec
        while True:
            try:
                self.fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(self.fd, ("%d %s" % (os.getpid(), time.strftime("%Y/%m/%d %H:%M:%S"))).encode("ascii"))
                return self
            except FileExistsError:
                try:
                    if time.time() - os.stat(str(self.path)).st_mtime > self.stale_sec:
                        os.remove(str(self.path))
                        continue
                except OSError:
                    continue
                if time.monotonic() > deadline:
                    raise ConfigBusy(self.path.name)
                time.sleep(0.2)

    def __exit__(self, *exc):
        try:
            os.close(self.fd)
        finally:
            try:
                os.remove(str(self.path))
            except OSError:
                pass


def update_json(path: Path, changes: Dict[str, Any], backup_dir: Path,
                expected: Optional[Dict[str, Any]] = None) -> Path:
    """変更する項目だけを、最新のファイル内容に上書きして保存する（他の項目は消さない）。

    expected（画面に表示したときの値）を渡すと、その項目が今のファイルで違う値になっている場合
    （他の人が先に同じ項目を保存した）は保存せず ConfigConflict にする。
    後から保存した人が、先の人の変更を気付かずに消すのを防ぐ（楽観的排他）。"""
    with _FileLock(path):
        raw = path.read_bytes()
        data = json.loads(raw.decode("utf-8-sig"))
        if expected:
            diff = [k for k, v in expected.items() if data.get(k) != v]
            if diff:
                raise ConfigConflict(diff)
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / ("%s_%s%s" % (path.stem, time.strftime("%Y%m%d_%H%M%S"), path.suffix))
        with open(backup, "wb") as fp:
            fp.write(raw)
        data.update(changes)
        tmp = path.with_name(path.name + ".tmp%d" % os.getpid())
        with open(tmp, "w", encoding="utf-8") as fp:
            json.dump(data, fp, ensure_ascii=False, indent=2)
            fp.write("\n")
        os.replace(tmp, path)
        return backup
