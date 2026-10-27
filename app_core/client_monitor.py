"""ブラウザーとバックエンドの状態監視（基盤仕様書 2.9）。

方針
----
* ブラウザーは定期的に心拍（heartbeat）を送る。
* ブラウザーがバックグラウンドへ移ったときは信号（background）を送る。
  バックグラウンド中のタブはブラウザー側でタイマーが間引かれたり凍結されたり
  するため、心拍が止まっても「切断」とは扱わない（background_timeout_sec=0 で無期限）。
* フォアグラウンド復帰・スリープ復帰を検知したら、待機猶予（resume_grace_sec）を
  設けて、その間は失効判定・空き判定・自動終了を行わない。
* サーバー自身のスリープ復帰は、監視ループの経過時間の飛びで検知する。
* 表示中のまま心拍が途絶えた画面（lost）は、「閉じた」合図（pagehide）が来ていない限り
  開いているものとみなし、silent_client_hold_sec の間は自動終了しない。
  ブラウザーだけが止まっている（OS がブラウザーを先に止める・復帰が遅れる・ダイアログ表示中・
  非表示の合図が届かないまま凍結 など）のか、本当に閉じたのかは区別できないため、終了しない側に倒す。
* 自動終了は「接続中のブラウザーが 1 つも無い（バックグラウンドも途絶中の画面も無い）」
  「実行中処理が無い」「猶予期間外」の状態が idle 分続いたときだけ行う。
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from .config import MonitorConfig
from .jobs import JobTracker

STATE_ACTIVE = "active"          # フォアグラウンドで心拍あり
STATE_BACKGROUND = "background"  # バックグラウンド（心拍停止を許容）
STATE_LOST = "lost"              # フォアグラウンドのまま心拍が途絶えた

BACKGROUND_EVENTS = {"background", "hidden", "freeze", "pagehide-persisted"}
FOREGROUND_EVENTS = {"foreground", "visible", "resume", "page-resume", "pageshow", "online", "sleep-resume"}
RESUME_EVENTS = {"resume", "page-resume", "pageshow", "online", "sleep-resume"}
CLOSE_EVENTS = {"closed"}


@dataclass
class ClientInfo:
    client_id: str
    page: str
    state: str
    created_wall: float
    last_seen_mono: float
    last_seen_wall: float
    user_agent: str = ""
    background_since_wall: Optional[float] = None
    last_event: str = "register"
    heartbeats: int = 0
    lost_since_mono: Optional[float] = None
    hold_expired: bool = False      # 途絶後の保持期限を過ぎた（閉じたものとみなした）
    events: List[str] = field(default_factory=list)

    def public(self, now_mono: float) -> Dict[str, Any]:
        return {
            "client_id": self.client_id,
            "page": self.page,
            "state": self.state,
            "silence_sec": round(now_mono - self.last_seen_mono, 1),
            "last_seen": time.strftime("%Y/%m/%d %H:%M:%S", time.localtime(self.last_seen_wall)),
            "background_since": (
                time.strftime("%Y/%m/%d %H:%M:%S", time.localtime(self.background_since_wall))
                if self.background_since_wall else None
            ),
            "last_event": self.last_event,
            "heartbeats": self.heartbeats,
            "recent_events": self.events[-8:],
        }


class ClientMonitor:
    def __init__(
        self,
        cfg: MonitorConfig,
        jobs: JobTracker,
        logger: logging.Logger,
        on_auto_exit: Optional[Callable[[str], None]] = None,
        clock_wall: Callable[[], float] = time.time,
        clock_mono: Callable[[], float] = time.monotonic,
    ):
        self.cfg = cfg
        self.jobs = jobs
        self.log = logger
        self.on_auto_exit = on_auto_exit
        self._wall = clock_wall
        self._mono = clock_mono
        self._lock = threading.RLock()
        self._clients: Dict[str, ClientInfo] = {}
        start_mono = self._mono()
        self._started_mono = start_mono
        self._idle_since_mono: Optional[float] = start_mono
        self._grace_until_mono: float = 0.0
        self._last_tick_mono: Optional[float] = None
        self._last_tick_wall: Optional[float] = None
        self._exit_requested = False
        self._events: List[Dict[str, Any]] = []
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    # ------------------------------------------------------------------ 受信
    def _record(self, kind: str, **detail: Any) -> None:
        item = {"at": time.strftime("%Y/%m/%d %H:%M:%S", time.localtime(self._wall())), "kind": kind}
        item.update(detail)
        self._events.append(item)
        del self._events[:-50]

    def _touch(self, c: ClientInfo, now_m: float) -> None:
        c.last_seen_mono = now_m
        c.last_seen_wall = self._wall()

    def _set_state(self, c: ClientInfo, state: str, reason: str) -> None:
        if c.state == state:
            return
        prev = c.state
        c.state = state
        if state == STATE_BACKGROUND:
            c.background_since_wall = self._wall()
        elif state == STATE_ACTIVE:
            c.background_since_wall = None
        c.lost_since_mono = self._mono() if state == STATE_LOST else None
        c.hold_expired = False
        self.log.info("クライアント状態 %s: %s → %s（%s）", c.client_id[:8], prev, state, reason)
        if state == STATE_LOST and self.cfg.silent_client_hold_sec > 0:
            self.log.info("  閉じた合図が無いため、画面は開いているものとみなし最長 %.1f 時間は自動終了しません",
                          self.cfg.silent_client_hold_sec / 3600)

    def _ensure(self, client_id: str, page: str = "", visibility: str = "visible", ua: str = "") -> ClientInfo:
        c = self._clients.get(client_id)
        if c is None:
            now_m = self._mono()
            c = ClientInfo(
                client_id=client_id,
                page=page,
                state=STATE_BACKGROUND if visibility == "hidden" else STATE_ACTIVE,
                created_wall=self._wall(),
                last_seen_mono=now_m,
                last_seen_wall=self._wall(),
                user_agent=ua[:200],
            )
            if c.state == STATE_BACKGROUND:
                c.background_since_wall = self._wall()
            self._clients[client_id] = c
            self._idle_since_mono = None
            self.log.info("クライアント登録 %s page=%s state=%s", client_id[:8], page, c.state)
        return c

    def register(self, client_id: str, page: str, visibility: str, ua: str = "") -> Dict[str, Any]:
        with self._lock:
            c = self._ensure(client_id, page, visibility, ua)
            self._touch(c, self._mono())
            c.last_event = "register"
            return self._client_reply(c)

    def heartbeat(self, client_id: str, visibility: str, page: str = "", reason: str = "") -> Dict[str, Any]:
        with self._lock:
            known = client_id in self._clients
            c = self._ensure(client_id, page, visibility)
            now_m = self._mono()
            self._touch(c, now_m)
            c.heartbeats += 1
            if visibility == "hidden":
                self._set_state(c, STATE_BACKGROUND, "心拍(hidden)")
            else:
                self._set_state(c, STATE_ACTIVE, "心拍(visible)")
            c.last_event = "heartbeat:" + (reason or "timer")
            reply = self._client_reply(c)
            reply["registered"] = not known
            return reply

    def signal(self, client_id: str, event: str, visibility: str = "", page: str = "",
               detail: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        event = (event or "").strip().lower()
        detail = detail or {}
        with self._lock:
            if event in CLOSE_EVENTS:
                c = self._clients.pop(client_id, None)
                self.log.info("クライアント終了 %s（%s）", client_id[:8], detail.get("reason", "pagehide"))
                self._record("closed", client=client_id[:8])
                if not self._present():
                    self._idle_since_mono = self._mono()
                return {"ok": True, "known": c is not None}
            c = self._ensure(client_id, page, visibility or ("hidden" if event in BACKGROUND_EVENTS else "visible"))
            now_m = self._mono()
            self._touch(c, now_m)
            c.last_event = event
            c.events.append("%s %s" % (time.strftime("%H:%M:%S", time.localtime(self._wall())), event))
            del c.events[:-20]
            if event in BACKGROUND_EVENTS:
                self._set_state(c, STATE_BACKGROUND, "信号:" + event)
                self._record("background", client=client_id[:8], event=event)
            elif event in FOREGROUND_EVENTS:
                # 凍結からの再開などで、まだ非表示のままなら background を維持する
                if visibility == "hidden":
                    self._set_state(c, STATE_BACKGROUND, "信号:%s(非表示のまま)" % event)
                else:
                    self._set_state(c, STATE_ACTIVE, "信号:" + event)
                if event in RESUME_EVENTS:
                    gap = detail.get("gap_ms") or detail.get("away_ms")
                    self._begin_grace("ブラウザー復帰(%s)" % event, gap_ms=gap)
                self._record("foreground", client=client_id[:8], event=event)
            else:
                self.log.info("未知の信号 %s from %s", event, client_id[:8])
            return self._client_reply(c)

    def _client_reply(self, c: ClientInfo) -> Dict[str, Any]:
        return {"ok": True, "client_state": c.state}

    # ------------------------------------------------------------------ 判定
    def _present(self) -> List[ClientInfo]:
        return [c for c in self._clients.values() if c.state in (STATE_ACTIVE, STATE_BACKGROUND)]

    def _silent_held(self, now_m: float) -> List[ClientInfo]:
        """心拍は途絶えたが「閉じた」合図の無い画面のうち、保持期限内のもの（自動終了を止める）。"""
        hold = self.cfg.silent_client_hold_sec
        if hold <= 0:
            return []
        return [c for c in self._clients.values()
                if c.state == STATE_LOST and c.lost_since_mono is not None and now_m - c.lost_since_mono < hold]

    def _suppress_reasons(self, present: List[ClientInfo], held: List[ClientInfo], in_grace: bool) -> List[str]:
        reasons: List[str] = []
        if any(c.state == STATE_BACKGROUND for c in present):
            reasons.append("background_client")
        if held:
            reasons.append("silent_client")
        if in_grace:
            reasons.append("resume_grace")
        if self.jobs.count():
            reasons.append("jobs_running")
        return reasons

    def _begin_grace(self, reason: str, gap_ms: Any = None) -> None:
        now_m = self._mono()
        self._grace_until_mono = max(self._grace_until_mono, now_m + self.cfg.resume_grace_sec)
        # 復帰直後は全クライアントの沈黙時間を数え直す（スリープ中の未受信で失効させない）
        for c in self._clients.values():
            c.last_seen_mono = max(c.last_seen_mono, now_m)
            if c.state == STATE_LOST:
                self._set_state(c, STATE_ACTIVE, "復帰猶予で再判定")
        if self._idle_since_mono is not None:
            self._idle_since_mono = now_m
        self.log.info("復帰を検知: %s（猶予 %d 秒）gap=%s", reason, self.cfg.resume_grace_sec, gap_ms)
        self._record("resume", reason=reason, gap_ms=gap_ms)

    def tick(self) -> Dict[str, Any]:
        """監視ループ 1 回分。テストから直接呼べるよう判定結果を返す。"""
        with self._lock:
            now_m = self._mono()
            now_w = self._wall()
            sleep_detected = False
            if self._last_tick_mono is not None and self._last_tick_wall is not None:
                elapsed = max(now_m - self._last_tick_mono, now_w - self._last_tick_wall)
                if elapsed - self.cfg.watchdog_interval_sec > self.cfg.sleep_gap_threshold_sec:
                    sleep_detected = True
                    self._begin_grace("サーバー側でスリープ/停止からの復帰（%.0f 秒の空白）" % elapsed,
                                      gap_ms=int(elapsed * 1000))
            self._last_tick_mono = now_m
            self._last_tick_wall = now_w

            in_grace = now_m < self._grace_until_mono
            for c in list(self._clients.values()):
                silence = now_m - c.last_seen_mono
                if in_grace:
                    continue
                if c.state == STATE_ACTIVE and silence > self.cfg.foreground_timeout_sec:
                    self._set_state(c, STATE_LOST, "心拍途絶 %.0f 秒" % silence)
                    self._record("lost", client=c.client_id[:8], silence=round(silence))
                elif (c.state == STATE_BACKGROUND and self.cfg.background_timeout_sec > 0
                      and silence > self.cfg.background_timeout_sec):
                    self._set_state(c, STATE_LOST, "バックグラウンド上限 %.0f 秒" % silence)
                elif c.state == STATE_LOST and c.lost_since_mono is not None:
                    lost_for = now_m - c.lost_since_mono
                    hold = self.cfg.silent_client_hold_sec
                    if hold > 0 and not c.hold_expired and lost_for >= hold:
                        c.hold_expired = True
                        self.log.info("心拍が途絶えた画面 %s は %.1f 時間戻らないため、閉じたものとみなします",
                                      c.client_id[:8], lost_for / 3600)
                        self._record("silent_expired", client=c.client_id[:8], lost_sec=round(lost_for))
                    if lost_for > max(self.cfg.lost_client_retention_sec, hold):
                        self._clients.pop(c.client_id, None)

            present = self._present()
            held = self._silent_held(now_m)
            background = [c for c in present if c.state == STATE_BACKGROUND]
            running = self.jobs.count()
            suppress = self._suppress_reasons(present, held, in_grace)

            if present or running or held:
                self._idle_since_mono = None
            elif self._idle_since_mono is None:
                self._idle_since_mono = now_m
                self.log.info("接続中のブラウザーが無くなりました（空き判定開始）")

            idle_sec = (now_m - self._idle_since_mono) if self._idle_since_mono is not None else 0.0
            limit = self.cfg.auto_exit_idle_minutes * 60
            should_exit = (
                self.cfg.auto_exit_enabled
                and not self._exit_requested
                and self._idle_since_mono is not None
                and not suppress
                and idle_sec >= limit
            )
            decision = {
                "sleep_detected": sleep_detected,
                "present": len(present),
                "background": len(background),
                "silent": len(held),
                "running_jobs": running,
                "suppress": suppress,
                "idle_sec": round(idle_sec, 1),
                "should_exit": should_exit,
            }
            if should_exit:
                self._exit_requested = True
                reason = "自動終了: ブラウザー接続なしが %.0f 分継続" % (idle_sec / 60)
                self.log.info(reason)
                self._record("auto_exit", idle_sec=round(idle_sec))
        if should_exit and self.on_auto_exit is not None:
            self.on_auto_exit(reason)
        return decision

    # ------------------------------------------------------------------ 状態
    def status(self) -> Dict[str, Any]:
        with self._lock:
            now_m = self._mono()
            idle_sec = (now_m - self._idle_since_mono) if self._idle_since_mono is not None else 0.0
            in_grace = now_m < self._grace_until_mono
            present = self._present()
            held = self._silent_held(now_m)
            suppress = self._suppress_reasons(present, held, in_grace)
            return {
                "clients": [c.public(now_m) for c in self._clients.values()],
                "present": len(present),
                "silent": len(held),
                "silent_client_hold_sec": self.cfg.silent_client_hold_sec,
                "idle_sec": round(idle_sec, 1),
                "auto_exit_enabled": self.cfg.auto_exit_enabled,
                "auto_exit_idle_minutes": self.cfg.auto_exit_idle_minutes,
                "grace_remaining_sec": round(max(0.0, self._grace_until_mono - now_m), 1),
                "suppress": suppress,
                "jobs": self.jobs.snapshot(),
                "events": list(self._events[-20:]),
            }

    # ------------------------------------------------------------------ スレッド
    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="client-monitor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def _run(self) -> None:
        self.log.info("監視開始 auto_exit=%s idle=%.1f分 背景失効=%s秒",
                      self.cfg.auto_exit_enabled, self.cfg.auto_exit_idle_minutes,
                      self.cfg.background_timeout_sec or "無期限")
        while not self._stop.wait(self.cfg.watchdog_interval_sec):
            try:
                self.tick()
            except Exception:  # 監視が止まるとアプリ全体の判断ができないため継続する
                self.log.exception("監視ループで例外")
