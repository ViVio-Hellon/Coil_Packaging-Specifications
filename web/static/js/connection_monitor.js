/*
 * ブラウザー ⇔ バックエンドの接続監視（共通基盤）
 *
 *  - 心拍（heartbeat）を定期送信。表示中は heartbeat_ms、非表示中は hidden_heartbeat_ms 間隔
 *  - バックグラウンド移行（visibilitychange:hidden / freeze）で信号送信。ページを離れたら「閉じた」、「戻る」で戻ったら復帰
 *    ※ 非表示タブはブラウザーがタイマーを間引く・凍結するため心拍が止まることがある。
 *      サーバーは background 信号を受けたクライアントを、心拍が止まっても切断扱いにしない。
 *  - フォアグラウンド復帰（visible / pageshow / resume / online）で信号＋即時心拍
 *  - スリープ復帰検知：一定間隔のタイマーの「時刻の飛び」で判定し sleep-resume 信号
 *    （壁時計 Date.now と、時刻合わせの影響を受けない performance.now の大きい方で判定。
 *      復帰後に時計が戻っても検知を逃さない。非表示中もタイマー間引きより長い空白なら検知）
 *  - 非表示・凍結の合図は sendBeacon に加え、心拍（keepalive）でも送る（片方が届かなくても伝わる）
 *  - サーバー再起動検知：instance_id の変化で 'restart' イベント
 *  - 切断時は画面上部に表示し、自動再接続（指数バックオフ）＋手動の再接続・再読込ボタン
 */
(function () {
  'use strict';

  var boot = {};
  try { boot = JSON.parse(document.body.getAttribute('data-boot') || '{}'); } catch (e) { boot = {}; }
  var cfg = {
    heartbeatMs: (boot.monitor && boot.monitor.heartbeat_ms) || 15000,
    hiddenHeartbeatMs: (boot.monitor && boot.monitor.hidden_heartbeat_ms) || 60000,
    sleepGapMs: (boot.monitor && boot.monitor.sleep_gap_ms) || 30000,
    tickMs: 2000,
    requestTimeoutMs: 8000,
    page: location.pathname
  };

  function uuid() {
    if (window.crypto && crypto.randomUUID) { return crypto.randomUUID().replace(/-/g, ''); }
    var s = '';
    for (var i = 0; i < 32; i++) { s += Math.floor(Math.random() * 16).toString(16); }
    return s;
  }

  var clientId = uuid();
  var instanceId = null;
  var connected = null;          // null=未確認 true/false
  var hbTimer = null;
  var backoffMs = 0;
  var nextRetryAt = 0;
  var HIDDEN_SLEEP_GAP_MS = 5 * 60 * 1000;   // 非表示中はタイマーが 1 分に 1 回程度まで間引かれるため長めに見る
  function perfNow() { return (window.performance && performance.now) ? performance.now() : Date.now(); }
  var lastTick = Date.now();
  var lastPerf = perfNow();
  function resetTick() { lastTick = Date.now(); lastPerf = perfNow(); }
  var hiddenAt = document.visibilityState === 'hidden' ? Date.now() : null;
  var listeners = { restart: [], resume: [], state: [] };
  var started = false;
  var stopped = false;           // アプリを終了した後は監視しない（切断表示・再接続をしない）

  function emit(name, arg) {
    (listeners[name] || []).forEach(function (fn) {
      try { fn(arg); } catch (e) { if (window.console) { console.error(e); } }
    });
  }

  /* 保存していない変更の知らせ（外からの停止を断る判断に使う）。
     sheet は、このタブがマスタ整備で取り込んだデータの番号（未保存かどうかはサーバーが持つ） */
  var dirty = false;
  /* 合図の通し番号と、ページを離れる途中か。「閉じた」のあとに「裏に回った」が届いても（順番が逆でも）、
     サーバーが閉じた画面を数え直さないための印。戻ってきたら leaving を下ろす */
  var seq = 0;
  var leaving = false;
  function body(more) {
    var sheet = '';
    try { sheet = sessionStorage.getItem('maintenance.sheet') || ''; } catch (e) { /* noop */ }
    var b = { client_id: clientId, visibility: visibility(), page: cfg.page, dirty: dirty, sheet: sheet,
      seq: ++seq, leaving: leaving };
    Object.keys(more || {}).forEach(function (k) { b[k] = more[k]; });
    return b;
  }

  function visibility() { return document.visibilityState === 'hidden' ? 'hidden' : 'visible'; }

  function postJson(url, data, opts) {
    opts = opts || {};
    var ctrl = window.AbortController ? new AbortController() : null;
    var timer = ctrl ? setTimeout(function () { ctrl.abort(); }, opts.timeoutMs || cfg.requestTimeoutMs) : null;
    return fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
      cache: 'no-store',
      keepalive: !!opts.keepalive,
      signal: ctrl ? ctrl.signal : undefined
    }).then(function (res) {
      if (timer) { clearTimeout(timer); }
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok) { var err = new Error(data.error || ('HTTP ' + res.status)); err.status = res.status; throw err; }
        return data;
      });
    }, function (err) { if (timer) { clearTimeout(timer); } throw err; });
  }

  /* ページが隠れる・閉じる瞬間でも届きやすい送信（sendBeacon → fetch keepalive） */
  function beacon(event, detail) {
    var payload = JSON.stringify(body({ event: event, detail: detail || {} }));
    var ok = false;
    if (navigator.sendBeacon) {
      try { ok = navigator.sendBeacon('/api/client/signal', new Blob([payload], { type: 'text/plain' })); } catch (e) { ok = false; }
    }
    if (!ok) {
      try {
        fetch('/api/client/signal', { method: 'POST', body: payload, keepalive: true,
          headers: { 'Content-Type': 'text/plain' } }).catch(function () {});
      } catch (e) { /* 送れなくても継続 */ }
    }
  }

  /* 心拍を keepalive で 1 回送る（ページが隠れる・凍結する瞬間の予備。応答は待たない） */
  function keepaliveHeartbeat(reason) {
    try {
      fetch('/api/client/heartbeat', { method: 'POST', keepalive: true, cache: 'no-store',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body({ reason: reason }))
      }).catch(function () {});
    } catch (e) { /* 送れなくても継続 */ }
  }

  function signal(event, detail) {
    return postJson('/api/client/signal', body({ event: event, detail: detail || {} })).then(handleReply, function () { setConnected(false); });
  }

  function handleReply(data) {
    if (data && data.instance_id) {
      if (instanceId && data.instance_id !== instanceId) {
        instanceId = data.instance_id;
        emit('restart', { instance_id: data.instance_id });
      } else {
        instanceId = data.instance_id;
      }
    }
    setConnected(true);
    return data;
  }

  function setConnected(ok, reason) {
    if (stopped) { return; }
    var changed = connected !== ok;
    connected = ok;
    if (ok) { backoffMs = 0; }
    renderStatus(reason);
    if (changed) { emit('state', { connected: ok, reason: reason || '' }); }
  }

  function heartbeat(reason) {
    clearTimeout(hbTimer);
    if (stopped) { return Promise.resolve(null); }
    return postJson('/api/client/heartbeat', body({ reason: reason || 'timer' }))
      .then(function (data) { handleReply(data); schedule(); return data; },
        function () {
          backoffMs = backoffMs ? Math.min(backoffMs * 2, 30000) : 2000;
          setConnected(false, navigator.onLine === false ? 'offline' : '');
          schedule();
          return null;
        });
  }

  function schedule() {
    clearTimeout(hbTimer);
    if (stopped) { return; }
    var delay;
    if (connected === false && backoffMs) {
      delay = backoffMs;
    } else {
      delay = visibility() === 'visible' ? cfg.heartbeatMs : cfg.hiddenHeartbeatMs;
    }
    nextRetryAt = Date.now() + delay;
    hbTimer = setTimeout(function () { heartbeat('timer'); }, delay);
  }

  function onResume(kind, detail) {
    if (stopped) { return; }
    detail = detail || {};
    signal(kind === 'sleep' ? 'sleep-resume' : (kind === 'online' ? 'online' : 'resume'), detail);
    heartbeat(kind).then(function () { emit('resume', { kind: kind, detail: detail }); });
  }

  /* ---------------- 画面表示 ---------------- */
  var chip = null, chipText = null, banner = null, bannerText = null;

  function ensureUi() {
    chip = document.getElementById('conn');
    chipText = chip ? chip.querySelector('.conn-text') : null;
    banner = document.getElementById('conn-banner');
    bannerText = banner ? banner.querySelector('.banner-text') : null;
    if (banner) {
      var retry = banner.querySelector('[data-action="retry"]');
      var reload = banner.querySelector('[data-action="reload"]');
      if (retry) { retry.addEventListener('click', function () { heartbeat('manual'); }); }
      if (reload) { reload.addEventListener('click', function () { location.reload(); }); }
    }
  }

  function renderStatus(reason) {
    if (chip) {
      chip.setAttribute('data-state', connected === true ? 'ok' : (connected === false ? 'ng' : 'wait'));
      if (chipText) { chipText.textContent = connected === true ? '接続中' : (connected === false ? '切断' : '接続確認中'); }
    }
    if (banner) {
      if (connected === false) {
        var sec = Math.max(0, Math.round((nextRetryAt - Date.now()) / 1000));
        var msg = reason === 'offline'
          ? 'ネットワークに接続されていません。'
          : 'アプリ（サーバー）に接続できません。自動で再接続しています' + (sec ? '（約' + sec + '秒後）' : '') + '。';
        if (bannerText) { bannerText.textContent = msg + ' 長時間つながらない場合は Start.vbs から起動し直してください。'; }
        banner.hidden = false;
      } else {
        banner.hidden = true;
      }
    }
  }

  /* ---------------- イベント ---------------- */
  function bindEvents() {
    document.addEventListener('visibilitychange', function () {
      if (document.visibilityState === 'hidden') {
        hiddenAt = Date.now();
        beacon('background', { reason: 'visibilitychange' });
        keepaliveHeartbeat('hidden');
        schedule();
      } else {
        var away = hiddenAt ? Date.now() - hiddenAt : 0;
        hiddenAt = null;
        resetTick();
        signal('foreground', { away_ms: away });
        heartbeat('foreground').then(function () { emit('resume', { kind: 'foreground', detail: { away_ms: away } }); });
      }
    });
    window.addEventListener('pagehide', function (e) {
      beacon('closed', { reason: 'pagehide', persisted: !!e.persisted });
      leaving = true;
    });
    window.addEventListener('pageshow', function (e) {
      if (e.persisted) { leaving = false; resetTick(); onResume('bfcache', {}); }
    });
    document.addEventListener('freeze', function () {
      beacon('freeze', { reason: 'freeze' });
      keepaliveHeartbeat('freeze');
    });
    document.addEventListener('resume', function () { resetTick(); onResume('page-resume', {}); });
    window.addEventListener('online', function () { onResume('online', {}); });
    window.addEventListener('offline', function () { setConnected(false, 'offline'); });

    /* スリープ復帰検知（タイマーの時刻が大きく飛んだら復帰とみなす）。
       壁時計は復帰後の時刻合わせで戻ることがあるため、単調な performance.now との大きい方を使う */
    setInterval(function () {
      if (stopped) { return; }
      var now = Date.now();
      var p = perfNow();
      var gap = Math.max(now - lastTick, p - lastPerf);
      lastTick = now;
      lastPerf = p;
      var hidden = document.visibilityState === 'hidden';
      if (gap > (hidden ? Math.max(cfg.sleepGapMs, HIDDEN_SLEEP_GAP_MS) : cfg.sleepGapMs)) {
        onResume('sleep', { gap_ms: Math.round(gap), hidden: hidden });
      }
      if (connected === false) { renderStatus(); }
    }, cfg.tickMs);
  }

  function start() {
    if (started) { return; }
    started = true;
    ensureUi();
    bindEvents();
    renderStatus();
    postJson('/api/client/register', body())
      .then(function (data) {
        if (data.monitor) {
          cfg.heartbeatMs = data.monitor.heartbeat_ms || cfg.heartbeatMs;
          cfg.hiddenHeartbeatMs = data.monitor.hidden_heartbeat_ms || cfg.hiddenHeartbeatMs;
          cfg.sleepGapMs = data.monitor.sleep_gap_ms || cfg.sleepGapMs;
        }
        handleReply(data);
        schedule();
      }, function () { setConnected(false); backoffMs = 2000; schedule(); });
  }

  window.ConnectionMonitor = {
    start: start,
    on: function (name, fn) { (listeners[name] = listeners[name] || []).push(fn); },
    heartbeat: heartbeat,
    setDirty: function (on) { if (dirty !== !!on) { dirty = !!on; heartbeat('dirty'); } },
    clientId: function () { return clientId; },
    instanceId: function () { return instanceId; },
    isConnected: function () { return connected; },
    markDisconnected: function () { setConnected(false); backoffMs = backoffMs || 2000; schedule(); },
    stop: function () { stopped = true; clearTimeout(hbTimer); if (banner) { banner.hidden = true; } }
  };
})();
