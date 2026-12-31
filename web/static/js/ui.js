/* 画面共通: API 呼び出し・メッセージ表示（MsgBox 相当）・処理キュー */
(function () {
  'use strict';

  function ApiError(message, status, code, data) {
    this.name = 'ApiError';
    this.message = message;
    this.status = status;
    this.code = code || '';
    this.data = data || {};
  }
  ApiError.prototype = Object.create(Error.prototype);

  function request(method, url, body) {
    var ctrl = window.AbortController ? new AbortController() : null;
    var timer = ctrl ? setTimeout(function () { ctrl.abort(); }, 180000) : null;
    var init = { method: method, cache: 'no-store', headers: {}, signal: ctrl ? ctrl.signal : undefined };
    if (body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(body);
    }
    return fetch(url, init).then(function (res) {
      if (timer) { clearTimeout(timer); }
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok || data.ok === false) {
          throw new ApiError(data.error || ('通信エラー（HTTP ' + res.status + '）'), res.status, data.code, data);
        }
        return data;
      });
    }, function (err) {
      if (timer) { clearTimeout(timer); }
      if (window.ConnectionMonitor) { window.ConnectionMonitor.markDisconnected(); }
      throw new ApiError('サーバーに接続できませんでした。', 0, 'network', { cause: String(err) });
    });
  }

  /* ---------- 処理キュー（VBA のイベント処理と同じく 1 件ずつ順番に実行） ---------- */
  function OpQueue(onError) {
    this.items = [];
    this.running = false;
    this.onError = onError;
  }
  OpQueue.prototype.push = function (fn, key) {
    var last = this.items[this.items.length - 1];
    if (key && last && last.key === key) {   // 直前の未実行分だけを最新に置き換える
      last.fn = fn;
      return last.promise;
    }
    var item = { fn: fn, key: key };
    item.promise = new Promise(function (resolve, reject) { item.resolve = resolve; item.reject = reject; });
    item.promise.catch(function () {});
    this.items.push(item);
    this.run();
    return item.promise;
  };
  OpQueue.prototype.pending = function (key) {
    return this.items.some(function (i) { return i.key === key; });
  };
  OpQueue.prototype.run = function () {
    var self = this;
    if (self.running) { return; }
    self.running = true;
    (function next() {
      var item = self.items.shift();
      if (!item) { self.running = false; return; }
      Promise.resolve().then(item.fn).then(function (v) { item.resolve(v); next(); }, function (e) {
        item.reject(e);
        if (self.onError) { self.onError(e); }
        next();
      });
    })();
  };

  /* ---------- メッセージ（MsgBox 相当） ---------- */
  var msgQueue = Promise.resolve();
  var ICONS = { critical: '×', exclamation: '!', information: 'i' };

  function showMessage(m) {
    msgQueue = msgQueue.then(function () {
      return new Promise(function (resolve) {
        var modal = document.getElementById('modal');
        if (!modal) { window.alert(m.text); resolve(); return; }
        modal.querySelector('.modal-title').textContent = m.title || document.title;
        var icon = modal.querySelector('.modal-icon');
        icon.textContent = ICONS[m.kind] || 'i';
        icon.setAttribute('data-kind', m.kind || 'information');
        modal.querySelector('.modal-text').textContent = m.text;
        var ok = modal.querySelector('.modal-ok');
        var prev = document.activeElement;
        modal.hidden = false;
        ok.focus();
        function close() {
          modal.hidden = true;
          ok.removeEventListener('click', close);
          modal.removeEventListener('keydown', onKey);
          if (prev && prev.focus) { try { prev.focus(); } catch (e) { /* noop */ } }
          resolve();
        }
        function onKey(e) { if (e.key === 'Escape' || e.key === 'Enter') { e.preventDefault(); close(); } }
        ok.addEventListener('click', close);
        modal.addEventListener('keydown', onKey);
      });
    });
    return msgQueue;
  }

  /* 確認（はい／いいえ）。戻り値: Promise<boolean> */
  function confirmDialog(m) {
    msgQueue = msgQueue.then(function () {
      return new Promise(function (resolve) {
        var modal = document.getElementById('modal');
        if (!modal) { resolve(window.confirm(m.text)); return; }
        var actions = modal.querySelector('.modal-actions');
        var ok = modal.querySelector('.modal-ok');
        var cancel = el('button', { type: 'button', 'class': 'modal-cancel' }, m.cancelText || 'キャンセル');
        var okText = ok.textContent;
        ok.textContent = m.okText || 'OK';
        actions.insertBefore(cancel, ok);
        modal.querySelector('.modal-title').textContent = m.title || document.title;
        var icon = modal.querySelector('.modal-icon');
        icon.textContent = ICONS[m.kind] || '?';
        icon.setAttribute('data-kind', m.kind || 'exclamation');
        modal.querySelector('.modal-text').textContent = m.text;
        var prev = document.activeElement;
        modal.hidden = false;
        cancel.focus();                       // 誤操作で終了しないよう「キャンセル」を既定に
        function close(result) {
          modal.hidden = true;
          ok.textContent = okText;
          ok.removeEventListener('click', onOk);
          cancel.removeEventListener('click', onCancel);
          modal.removeEventListener('keydown', onKey);
          actions.removeChild(cancel);
          if (prev && prev.focus) { try { prev.focus(); } catch (e) { /* noop */ } }
          resolve(result);
        }
        function onOk() { close(true); }
        function onCancel() { close(false); }
        function onKey(e) { if (e.key === 'Escape') { e.preventDefault(); close(false); } }
        ok.addEventListener('click', onOk);
        cancel.addEventListener('click', onCancel);
        modal.addEventListener('keydown', onKey);
      });
    });
    return msgQueue;
  }

  /* ---------- アプリの終了（全画面のアプリバーの［終了］・状態画面の停止ボタン） ---------- */
  var exiting = false;
  function exitApp() {
    if (exiting) { return Promise.resolve(false); }
    return confirmDialog({ title: '終了', kind: 'exclamation', okText: '終了する',
      text: 'コイル包装仕様表示を終了します。\n開いているほかの画面（タブ）も使えなくなります。\n\n次に使うときは Start.vbs（または業務ツールのランチャー）から起動してください。'
    }).then(function (yes) {
      if (!yes) { return false; }
      exiting = true;
      return request('POST', '/api/shutdown', { confirm: true, reason: '画面の［終了］' }).catch(function (e) {
        if (e.code !== 'jobs_running') { throw e; }
        var names = ((e.data && e.data.jobs) || []).map(function (j) { return j.name; }).join('、');
        return confirmDialog({ title: '終了', kind: 'exclamation', okText: '中断して終了',
          text: '処理を実行中です（' + names + '）。\n中断して終了しますか？（途中の処理は失われます）'
        }).then(function (force) {
          if (!force) { exiting = false; return null; }
          return request('POST', '/api/shutdown', { confirm: true, force: true, reason: '画面の［終了］（処理中を中断）' });
        });
      }).then(function (r) {
        if (!r) { return false; }
        showExited();
        return true;
      }, function (e) {
        exiting = false;
        return showMessage({ kind: 'exclamation', title: '終了', text: '終了できませんでした: ' + e.message }).then(function () { return false; });
      });
    });
  }

  function showExited() {
    if (window.ConnectionMonitor && window.ConnectionMonitor.stop) { window.ConnectionMonitor.stop(); }
    try { sessionStorage.clear(); } catch (e) { /* noop */ }
    var box = el('div', { 'class': 'exited', role: 'status' });
    box.appendChild(el('h1', null, '終了しました'));
    box.appendChild(el('p', null, 'このタブ（ウィンドウ）は閉じてかまいません。'));
    box.appendChild(el('p', { 'class': 'muted' }, '次に使うときは Start.vbs（または業務ツールのランチャー）から起動してください。'));
    document.body.textContent = '';
    document.body.appendChild(box);
    document.title = '終了しました';
    setTimeout(function () { try { window.close(); } catch (e) { /* 閉じられないブラウザーもある */ } }, 800);
  }

  /* ---------- デスクトップ版（窓）の × ---------- */
  var tauri = window.__TAURI__ && window.__TAURI__.core;
  if (tauri) {
    window.AppDesktop = {
      closeRequested: function () {
        tauri.invoke('close_ack');
        var quit = function () { return tauri.invoke('quit'); };
        if (exiting) { return; }
        var hb = window.ConnectionMonitor ? window.ConnectionMonitor.heartbeat('close') : Promise.resolve();
        hb.then(function () { return tauri.invoke('stop_reason'); }).then(function (why) {
          if (!why) { return quit(); }
          return confirmDialog({ title: '終了', kind: 'exclamation', okText: '終了する',
            text: why + '\n\nこのまま終了しますか？（保存していない内容は失われます）' }).then(function (yes) { if (yes) { return quit(); } });
        }).catch(quit);
      }
    };
  }

  document.addEventListener('DOMContentLoaded', function () {
    var b = document.getElementById('btn-exit');
    if (b) { b.addEventListener('click', function () { exitApp(); }); }
  });

  var toastTimer = null;
  function toast(text, ms) {
    var el = document.getElementById('toast');
    if (!el) { return; }
    el.textContent = text;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.hidden = true; }, ms || 3500);
  }

  function el(tag, attrs, text) {
    var e = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        if (k === 'class') { e.className = attrs[k]; } else { e.setAttribute(k, attrs[k]); }
      });
    }
    if (text !== undefined && text !== null) { e.textContent = text; }
    return e;
  }

  window.UI = {
    ApiError: ApiError,
    get: function (url) { return request('GET', url); },
    post: function (url, body) { return request('POST', url, body === undefined ? {} : body); },
    OpQueue: OpQueue,
    showMessage: showMessage,
    confirm: confirmDialog,
    exitApp: exitApp,
    desktop: !!tauri,
    toast: toast,
    el: el
  };
})();
