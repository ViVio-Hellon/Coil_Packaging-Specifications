"""実行中処理の追跡（停止前確認・自動終了の抑制に使用）。"""
from __future__ import annotations

import itertools
import threading
import time
from contextlib import contextmanager
from typing import Dict, Iterator, List


class JobTracker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: Dict[int, Dict[str, object]] = {}
        self._ids = itertools.count(1)

    @contextmanager
    def track(self, name: str) -> Iterator[int]:
        job_id = next(self._ids)
        with self._lock:
            self._jobs[job_id] = {"id": job_id, "name": name, "started_at": time.time()}
        try:
            yield job_id
        finally:
            with self._lock:
                self._jobs.pop(job_id, None)

    def count(self) -> int:
        with self._lock:
            return len(self._jobs)

    def snapshot(self) -> List[Dict[str, object]]:
        now = time.time()
        with self._lock:
            return [
                {"id": j["id"], "name": j["name"], "elapsed_sec": round(now - float(j["started_at"]), 1)}
                for j in self._jobs.values()
            ]
