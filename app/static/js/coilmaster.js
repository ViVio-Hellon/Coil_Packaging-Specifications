/*
 * コイル包装仕様マスタ画面（VBA UserForm「coilmaster」の Web 版）
 *
 * 画面は表示と入力のみ。抽出・選択時の詳細値はサーバー（CoilMasterForm）が決める。
 *   検索ボックス入力   → /filter  （FilterLB1）
 *   リスト選択の変更   → /select  （OnListChange）
 *   包装仕様書№クリック → コピー＋URL を開く（OnLabel88Click）
 */
(function () {
  'use strict';

  var URL_LABEL = 'lbl_v_url';
  var st = null;
  var formId = null;
  var filterPending = false;
  var lastFilterText = null;
  var composing = false;
  var reopening = false;
  var $ = function (id) { return document.getElementById(id); };
  var queue = new UI.OpQueue(handleOpError);

  function handleOpError(e) {
    if (e && e.code === 'form_not_found') { reopen('画面の状態が失われたため、開き直しました（最新データを再読込）'); return; }
    if (e && e.code === 'vba_runtime_error') { UI.showMessage({ kind: 'critical', title: 'Microsoft Visual Basic', text: e.message }); return; }
    if (e && e.code === 'network') { UI.toast('サーバーに接続できませんでした。接続が戻ったら操作し直してください。'); return; }
    UI.showMessage({ kind: 'critical', title: 'エラー', text: (e && e.message) || String(e) });
  }

  /* ---------------- 開く（UserForm_Initialize） ---------------- */
  function setLoading(on, text) {
    var ov = $('loading');
    if (!ov) { return; }
    ov.hidden = !on;
    if (text) { ov.querySelector('.loading-text').textContent = text; }
  }

  function openForm(notice) {
    setLoading(true, 'コイル包装仕様マスタを読み込んでいます…');
    return UI.post('/api/coilmaster/open', {}).then(function (s) {
      apply(s);
      setLoading(false);
      if (notice) { UI.toast(notice, 5000); }
      var p = Promise.resolve();
      (s.messages || []).forEach(function (m) { p = p.then(function () { return UI.showMessage(m); }); });
      return p;
    }, function (e) {
      setLoading(false);
      return UI.showMessage({ kind: 'critical', title: 'coilmaster 初期化エラー', text: e.message });
    });
  }

  function reopen(notice) {
    if (reopening) { return; }
    reopening = true;
    queue.items.length = 0;
    filterPending = false;
    openForm(notice).then(function () { reopening = false; }, function () { reopening = false; });
  }

  function apply(s) {
    st = s;
    formId = s.form_id;
    lastFilterText = s.search_text || '';
    $('form-title').textContent = s.caption;
    $('search-row').hidden = !s.built.search;
    $('lb1-wrap').hidden = !s.built.lb1;
    $('lb2-wrap').hidden = !s.built.lb2;
    $('details').hidden = !s.built.details;
    $('search-label').textContent = s.search_label;
    if ($('txSearch').value !== lastFilterText) { $('txSearch').value = lastFilterText; }
    renderHeaders('lb1-head', s.lb1_headers);
    renderHeaders('lb2-head', s.lb2_headers);
    renderList('1');
    renderList('2');
    buildDetails();
    renderCaptions();
    renderInfo();
  }

  function renderHeaders(id, headers) {
    var head = $(id);
    head.textContent = '';
    headers.forEach(function (h) { head.appendChild(UI.el('span', null, h)); });
  }

  function renderInfo() {
    var info = $('data-info');
    if (!st.data_info) { info.textContent = ''; return; }
    var d = st.data_info;
    var t = '読込元: ' + d.source + ' ／ ' + d.rows + '件 ／ ' + d.read_ms + 'ms';
    if (st.lb1_index_mode === 'vba_raw_index') { t += ' ／ ［検証モード: VBA と同じ行番号対応］'; }
    if (d.warnings && d.warnings.length) { t += ' ／ 注意: ' + d.warnings.join('、'); }
    info.textContent = t;
  }

  /* ---------------- リストボックス ---------------- */
  function listBox(lb) { return lb === '1' ? $('lbCoil') : $('lbCoilFilter'); }
  function rowsOf(lb) { return lb === '1' ? st.lb1 : st.lb2; }
  function indexOf(lb) { return lb === '1' ? st.lb1_index : st.lb2_index; }
  function setIndex(lb, i) { if (lb === '1') { st.lb1_index = i; } else { st.lb2_index = i; } }

  function renderList(lb) {
    var box = listBox(lb);
    var rows = rowsOf(lb);
    var sel = indexOf(lb);
    var frag = document.createDocumentFragment();
    for (var i = 0; i < rows.length; i++) {
      var r = document.createElement('div');
      r.className = 'lb-row' + (i === sel ? ' selected' : '');
      r.id = 'lb' + lb + '-r' + i;
      r.setAttribute('role', 'option');
      r.setAttribute('data-index', String(i));
      r.setAttribute('aria-selected', i === sel ? 'true' : 'false');
      for (var c = 0; c < rows[i].length; c++) {
        var span = document.createElement('span');
        span.textContent = rows[i][c];
        span.title = rows[i][c];
        r.appendChild(span);
      }
      frag.appendChild(r);
    }
    box.textContent = '';
    box.appendChild(frag);
    box.classList.toggle('pending', lb === '1' && filterPending);
    updateActive(lb);
  }

  function updateActive(lb) {
    var box = listBox(lb);
    var sel = indexOf(lb);
    if (sel >= 0) { box.setAttribute('aria-activedescendant', 'lb' + lb + '-r' + sel); }
    else { box.removeAttribute('aria-activedescendant'); }
  }

  function highlight(lb, prev, next, scroll) {
    var box = listBox(lb);
    var a = prev >= 0 ? $('lb' + lb + '-r' + prev) : null;
    var b = next >= 0 ? $('lb' + lb + '-r' + next) : null;
    if (a) { a.classList.remove('selected'); a.setAttribute('aria-selected', 'false'); }
    if (b) {
      b.classList.add('selected');
      b.setAttribute('aria-selected', 'true');
      if (scroll) { b.scrollIntoView({ block: 'nearest' }); }
    }
    updateActive(lb);
    if (box !== document.activeElement && scroll) { box.focus({ preventScroll: true }); }
  }

  /* lbCoil / lbCoilFilter の Change → OnListChange */
  function select(lb, idx, scroll) {
    if (!st || !formId) { return; }
    if (lb === '1' && filterPending) { return; }
    var cur = indexOf(lb);
    if (idx === cur) { return; }   // MSForms は同じ行の再選択では Change が起きない
    setIndex(lb, idx);
    highlight(lb, cur, idx, scroll);
    var fid = formId;
    queue.push(function () {
      return UI.post('/api/coilmaster/' + fid + '/select', { lb: lb, index: idx }).then(function (r) {
        if (fid !== formId) { return; }
        // 後続の選択がまだ待っているリストは、画面の選択（利用者の最新操作）を優先する
        if (!queue.pending('select1') && !filterPending) { syncIndex('1', r.lb1_index); }
        if (!queue.pending('select2')) { syncIndex('2', r.lb2_index); }
        if (r.changed && r.captions) { st.captions = r.captions; renderCaptions(); }
      });
    }, 'select' + lb);
  }

  /* サーバーの選択位置と画面の表示を合わせる（通常は同じ） */
  function syncIndex(lb, idx) {
    var cur = indexOf(lb);
    if (cur === idx) { return; }
    setIndex(lb, idx);
    highlight(lb, cur, idx, false);
  }

  function bindList(lb) {
    var box = listBox(lb);
    box.addEventListener('mousedown', function (e) {
      var row = e.target.closest ? e.target.closest('.lb-row') : null;
      if (!row) { return; }
      e.preventDefault();
      box.focus({ preventScroll: true });
      select(lb, parseInt(row.getAttribute('data-index'), 10), false);
    });
    box.addEventListener('keydown', function (e) {
      if (!st) { return; }
      var n = rowsOf(lb).length;
      if (!n) { return; }
      var cur = indexOf(lb);
      var page = Math.max(1, Math.floor(box.clientHeight / 20) - 1);
      var next;
      switch (e.key) {
        case 'ArrowDown': next = cur < 0 ? 0 : Math.min(n - 1, cur + 1); break;
        case 'ArrowUp': next = cur < 0 ? 0 : Math.max(0, cur - 1); break;
        case 'Home': next = 0; break;
        case 'End': next = n - 1; break;
        case 'PageDown': next = Math.min(n - 1, Math.max(0, cur) + page); break;
        case 'PageUp': next = Math.max(0, cur - page); break;
        default:
          if (e.key.length === 1 && !e.ctrlKey && !e.altKey && !e.metaKey) {
            next = matchEntry(lb, e.key, cur);
            if (next < 0) { e.preventDefault(); return; }
          } else { return; }
      }
      e.preventDefault();
      select(lb, next, true);
    });
  }

  /* 文字入力での行移動（ListBox の MatchEntry = fmMatchEntryComplete 相当）
     続けて入力した文字をつなげ、1 列目がその文字列で始まる行へ移動する。
     1 秒入力がなければ最初から。1 文字目は現在行の次から探す。 */
  var typed = { text: '', at: 0, lb: '' };
  function matchEntry(lb, key, cur) {
    var now = Date.now();
    if (typed.lb !== lb || now - typed.at > 1000) { typed.text = ''; }
    typed.lb = lb;
    typed.at = now;
    typed.text += key.toLowerCase();
    var rows = rowsOf(lb);
    var first = cur < 0 ? 0 : (typed.text.length === 1 ? cur + 1 : cur);
    for (var k = 0; k < rows.length; k++) {
      var i = (first + k) % rows.length;
      if ((rows[i][0] || '').toLowerCase().indexOf(typed.text) === 0) { return i; }
    }
    return -1;
  }

  /* ---------------- 検索（txSearch の Change → FilterLB1） ---------------- */
  function onSearchChanged() {
    if (!st || !st.built.search || !formId) { return; }
    var text = $('txSearch').value;
    if (text === lastFilterText) { return; }   // Change は値が変わったときだけ
    lastFilterText = text;
    filterPending = true;
    $('lbCoil').classList.add('pending');
    var fid = formId;
    var kw = text;
    queue.push(function () {
      return UI.post('/api/coilmaster/' + fid + '/filter', { keyword: kw }).then(function (r) {
        if (fid !== formId) { return; }
        st.lb1 = r.lb1;
        st.lb1_index = r.lb1_index;
        st.search_text = r.search_text;
        if (!queue.pending('filter')) { filterPending = false; }
        renderList('1');
      }, function (e) {
        if (!queue.pending('filter')) { filterPending = false; $('lbCoil').classList.remove('pending'); }
        throw e;
      });
    }, 'filter');
  }

  function bindSearch() {
    var tx = $('txSearch');
    tx.addEventListener('compositionstart', function () { composing = true; });
    tx.addEventListener('compositionend', function () { composing = false; onSearchChanged(); });
    tx.addEventListener('input', function (e) {
      if (composing || e.isComposing) { return; }
      onSearchChanged();
    });
  }

  /* ---------------- 詳細（BuildDetailLabels / ラベル Caption） ---------------- */
  function buildDetails() {
    var root = $('details');
    root.textContent = '';
    var pair = null;
    st.layout.forEach(function (sec) {
      var secEl = UI.el('section', { 'class': 'dsec dsec-' + sec.width, 'aria-label': sec.section });
      secEl.appendChild(UI.el('h2', { 'class': 'dsec-head' }, sec.section));
      sec.rows.forEach(function (r) {
        var row = UI.el('div', { 'class': 'drow' + (sec.width === 'full' && sec.section !== '指導書' ? ' wide-key' : '') });
        row.appendChild(UI.el('div', { 'class': 'dkey' }, r.key + '：'));
        var v;
        if (r.url) {
          v = UI.el('button', { 'class': 'dval url', id: r.label, type: 'button', 'data-hint': st.url_hint,
            'aria-label': r.key + '（' + st.url_hint + '）' });
          v.addEventListener('click', onUrlClick);
        } else {
          v = UI.el('div', { 'class': 'dval', id: r.label });
        }
        row.appendChild(v);
        secEl.appendChild(row);
      });
      if (sec.width === 'left' || sec.width === 'right') {
        if (!pair) { pair = UI.el('div', { 'class': 'dpair' }); root.appendChild(pair); }
        pair.appendChild(secEl);
      } else {
        pair = null;
        root.appendChild(secEl);
      }
    });
  }

  function renderCaptions() {
    if (!st.captions) { return; }
    Object.keys(st.captions).forEach(function (label) {
      var e = $(label);
      if (e) { e.textContent = st.captions[label]; }
    });
  }

  /* ---------------- 包装仕様書№クリック（OnLabel88Click） ---------------- */
  function copyByExecCommand(text) {
    if (text === '') { return false; }
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.top = '-1000px';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    ta.setSelectionRange(0, text.length);
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    document.body.removeChild(ta);
    return ok;
  }

  function copyAsync(text) {
    var p = (navigator.clipboard && window.isSecureContext)
      ? navigator.clipboard.writeText(text).then(function () { return true; }, function () { return false; })
      : Promise.resolve(false);
    return p.then(function (ok) {
      if (ok) { return true; }
      return UI.post('/api/system/clipboard', { text: text }).then(function (r) { return !!r.ok; }, function () { return false; });
    });
  }

  function onUrlClick() {
    if (!st || !st.captions || !formId) { return; }
    var text = st.captions[URL_LABEL] || '';
    // 1) コピー（ユーザー操作の中で同期的に実行）
    var copied = copyByExecCommand(text);
    // 2) URL を開く
    var win = null;
    try {
      win = window.open(st.target_url, '_blank');
      if (win) { try { win.opener = null; } catch (e) { /* noop */ } }
    } catch (e) { win = null; }
    var fid = formId;
    queue.push(function () {
      return UI.post('/api/coilmaster/' + fid + '/url-click', {}).then(function (r) {
        var t = r.copy_text;
        var p = (copied && t === text) ? Promise.resolve(true) : copyAsync(t);
        return p.then(function (ok) {
          var opened = win ? Promise.resolve(true)
            : UI.post('/api/system/open-target-url', {}).then(function (x) { return !!x.ok; }, function () { return false; });
          return opened.then(function (o) {
            UI.toast((ok ? '包装仕様書№「' + t + '」をコピーしました' : 'コピーできませんでした') +
              (o ? '' : '／URL を開けませんでした'));
          });
        });
      });
    });
  }

  /* ---------------- 起動・復帰 ---------------- */
  function onResume() {
    if (!formId) { return; }
    var fid = formId;
    UI.get('/api/coilmaster/' + fid + '/state').then(function () { /* 状態は保持されている */ }, function (e) {
      if (e.code === 'form_not_found') { reopen('サーバー側の画面状態が無くなっていたため、開き直しました（最新データを再読込）'); }
    });
  }

  document.addEventListener('DOMContentLoaded', function () {
    bindList('1');
    bindList('2');
    bindSearch();
    ConnectionMonitor.on('restart', function () {
      reopen('アプリ（サーバー）が再起動されたため、画面を開き直しました（最新データを再読込）');
    });
    ConnectionMonitor.on('resume', onResume);
    ConnectionMonitor.on('state', function (s) { if (s.connected) { onResume(); } });
    ConnectionMonitor.start();
    window.addEventListener('pagehide', function (e) {
      if (!e.persisted && formId && navigator.sendBeacon) {
        try { navigator.sendBeacon('/api/coilmaster/' + formId + '/close', new Blob(['{}'], { type: 'text/plain' })); } catch (x) { /* noop */ }
      }
    });
    openForm();
  });
})();
