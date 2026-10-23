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
    toast: toast,
    el: el
  };
})();
