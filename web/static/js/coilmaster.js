/*
 * 包装仕様表示画面
 *
 * 画面は表示と入力のみ。検索結果・選択時の詳細はサーバー（CoilMasterForm）が決める。
 *   検索ボックス       → /filter
 *   一覧の選択の変更   → /select
 *   コピーして閲覧を開く → 包装仕様書№をコピーし閲覧 URL を開く（VBA の包装仕様書№クリックと同じ）
 *   最新に更新         → DB から読み直し、検索文字と選択中の№を復元
 *   タブを移って戻ったとき → 前の画面状態をそのまま表示（DB は読まない）
 *   データの鮮度        → 一定間隔と画面に戻ったときに /freshness で確かめる
 *                         （他の PC での更新・日付の変化・設定の変更）。
 *                         戻ったとき・10 分以上操作が無いときは自動で読み直し、
 *                         操作中は案内だけ出す（操作中に内容を変えない）
 */
(function () {
  'use strict';

  var st = null;
  var formId = null;
  var filterPending = false;
  var lastFilterText = null;
  var composing = false;
  var reopening = false;
  var lastSelectedList = null;
  var $ = function (id) { return document.getElementById(id); };
  var queue = new UI.OpQueue(handleOpError);

  function handleOpError(e) {
    if (e && e.code === 'form_not_found') { reopen('画面の状態が失われたため、開き直しました（最新データを再読込）'); return; }
    if (e && e.code === 'network') { UI.toast('サーバーに接続できませんでした。接続が戻ったら操作し直してください。'); return; }
    UI.showMessage({ kind: 'exclamation', title: '包装仕様表示', text: (e && e.message) || String(e) });
  }

  /* ---------------- 開く・最新に更新 ---------------- */
  function setLoading(on, text) {
    $('loading').hidden = !on;
    if (text) { $('loading').querySelector('.loading-text').textContent = text; }
  }

  function remember() {
    if (!st) { return null; }
    return { search: $('txSearch').value, lb: st.summary ? lastSelectedList : null, summary: st.summary };
  }

  /* タブ（ページ）を行き来しても同じ画面状態を使うため、画面 ID をタブごとに覚えておく */
  var STORE_KEY = 'coilmaster.form';
  function saveSession() {
    try { sessionStorage.setItem(STORE_KEY, JSON.stringify({ id: formId, lb: lastSelectedList })); } catch (e) { /* noop */ }
  }
  function loadSession() {
    try { return JSON.parse(sessionStorage.getItem(STORE_KEY) || 'null'); } catch (e) { return null; }
  }

  /* 前の画面状態があればそれを表示（DB は読まない）。無ければ新しく開く */
  function resumeOrOpen() {
    var saved = loadSession();
    if (!saved || !saved.id) { return openForm(); }
    return UI.get('/api/coilmaster/' + saved.id + '/state').then(function (s) {
      lastSelectedList = saved.lb || null;
      apply(s);
      ['1', '2'].forEach(function (lb) {
        var i = indexOf(lb);
        var row = i >= 0 ? $('lb' + lb + '-r' + i) : null;
        if (row) { row.scrollIntoView({ block: 'nearest' }); }
      });
      checkFreshness(true);   // 別の画面（マスタ整備など）から戻ったとき、その間の変更を反映
    }, function () { return openForm(); });
  }

  function openForm(notice, keep, refresh) {
    setLoading(true, refresh ? '最新のデータを読み込んでいます…' : '包装仕様マスタを読み込んでいます…');
    return UI.post('/api/coilmaster/open', { refresh: !!refresh }).then(function (s) {
      apply(s);
      setLoading(false);
      var p = Promise.resolve();
      (s.messages || []).forEach(function (m) { p = p.then(function () { return UI.showMessage(m); }); });
      if (keep && (keep.search || keep.summary)) { p = p.then(function () { return restore(keep); }); }
      if (notice) { p = p.then(function () { UI.toast(notice, 4000); }); }
      return p;
    }, function (e) {
      setLoading(false);
      return UI.showMessage({ kind: 'critical', title: 'データを読み込めません', text: e.message });
    });
  }

  function reopen(notice, refresh) {
    if (reopening) { return; }
    reopening = true;
    var keep = remember();
    queue.items.length = 0;
    filterPending = false;
    openForm(notice, keep, refresh).then(function () { reopening = false; }, function () { reopening = false; });
  }

  /* 再読込前の検索文字・選択（納入先名＋包装仕様書№）を戻す */
  function restore(keep) {
    var p = Promise.resolve();
    if (keep.search) {
      $('txSearch').value = keep.search;
      p = runFilter(keep.search);
    }
    return p.then(function () {
      if (!keep.summary || !keep.lb) { return; }
      var rows = keep.lb === '2' ? st.lb2 : st.lb1;
      var noCol = keep.lb === '2' ? 1 : 3;
      for (var i = 0; i < rows.length; i++) {
        if (rows[i][0] === keep.summary.nyu && rows[i][noCol] === keep.summary.no) { select(keep.lb, i, true); return; }
      }
    });
  }

  function apply(s) {
    st = s;
    formId = s.form_id;
    saveSession();
    hideFresh();
    startFreshTimer();
    lastFilterText = s.search_text || '';
    if ($('txSearch').value !== lastFilterText) { $('txSearch').value = lastFilterText; }
    renderHeaders('lb1-head', s.lb1_headers);
    renderHeaders('lb2-head', s.lb2_headers);
    renderList('1');
    renderList('2');
    renderMissing();
    buildDetails();
    renderDetail();
    renderInfo();
    updateSearchUi();
  }

  function renderHeaders(id, headers) {
    var head = $(id);
    head.textContent = '';
    headers.forEach(function (h) { head.appendChild(UI.el('span', null, h)); });
  }

  function renderInfo() {
    var d = st.data_info;
    $('data-info').textContent = d ? '読込 ' + (d.loaded_at || '').slice(11) + '（' + d.rows + ' 件）' : '';
    $('data-info').title = d ? '読込元: ' + (d.label ? d.label + ' ' : '') + d.source + '\n読込時刻: ' + d.loaded_at +
      '\n読込時間: ' + d.read_ms + ' ms' +
      (d.warnings && d.warnings.length ? '\n注意: ' + d.warnings.join(' / ') : '') : '';
  }

  function renderMissing() {
    var box = $('lb2-missing');
    var miss = st.lb2_missing || [];
    box.hidden = miss.length === 0;
    if (miss.length) {
      box.querySelector('summary').textContent = 'データに無い№ ' + miss.length + ' 件';
      box.querySelector('p').textContent = miss.join('、') + '（マスタ整備画面で一覧を編集できます）';
    }
  }

  function updateSearchUi() {
    var text = $('txSearch').value;
    $('btn-clear').hidden = text === '';
    var n = st ? st.lb1.length : 0;
    var total = st ? st.total : 0;
    $('lb1-count').textContent = text.trim() ? n + ' / ' + total + ' 件' : '';
    $('lb1-total').textContent = total + ' 件';
    $('lb2-total').textContent = (st ? st.lb2.length : 0) + ' 件';
    var empty = $('lb1-empty');
    if (st && st.load_ok && n === 0 && !filterPending) {
      empty.hidden = false;
      empty.textContent = text.trim() ? '「' + text.trim() + '」に一致する納入先はありません' : 'データがありません';
    } else {
      empty.hidden = true;
    }
  }

  /* ---------------- 一覧 ---------------- */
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
        if ((lb === '1' && c === 3) || (lb === '2' && c === 1)) { span.className = 'no'; }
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
    var a = prev >= 0 ? $('lb' + lb + '-r' + prev) : null;
    var b = next >= 0 ? $('lb' + lb + '-r' + next) : null;
    if (a) { a.classList.remove('selected'); a.setAttribute('aria-selected', 'false'); }
    if (b) {
      b.classList.add('selected');
      b.setAttribute('aria-selected', 'true');
      if (scroll) { b.scrollIntoView({ block: 'nearest' }); }
    }
    updateActive(lb);
  }

  function select(lb, idx, scroll) {
    if (!st || !formId) { return; }
    if (lb === '1' && filterPending) { return; }
    var cur = indexOf(lb);
    if (idx === cur) { return; }
    setIndex(lb, idx);
    highlight(lb, cur, idx, scroll);
    lastSelectedList = lb;
    saveSession();
    var fid = formId;
    queue.push(function () {
      return UI.post('/api/coilmaster/' + fid + '/select', { lb: lb, index: idx }).then(function (r) {
        if (fid !== formId) { return; }
        // 後続の選択がまだ待っているリストは、画面の選択（利用者の最新操作）を優先する
        if (!queue.pending('select1') && !filterPending) { syncIndex('1', r.lb1_index); }
        if (!queue.pending('select2')) { syncIndex('2', r.lb2_index); }
        if (r.changed && r.captions) { st.captions = r.captions; st.summary = r.summary; renderDetail(); }
      });
    }, 'select' + lb);
  }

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
    box.addEventListener('dblclick', function (e) {
      if (e.target.closest && e.target.closest('.lb-row')) { copyAndOpen(true); }
    });
    box.addEventListener('keydown', function (e) {
      if (!st) { return; }
      var n = rowsOf(lb).length;
      if (!n) { return; }
      var cur = indexOf(lb);
      var page = Math.max(1, Math.floor(box.clientHeight / 26) - 1);
      var next;
      switch (e.key) {
        case 'ArrowDown': next = cur < 0 ? 0 : Math.min(n - 1, cur + 1); break;
        case 'ArrowUp':
          if (lb === '1' && cur <= 0) { e.preventDefault(); $('txSearch').focus(); return; }
          next = cur < 0 ? 0 : Math.max(0, cur - 1); break;
        case 'Home': next = 0; break;
        case 'End': next = n - 1; break;
        case 'PageDown': next = Math.min(n - 1, Math.max(0, cur) + page); break;
        case 'PageUp': next = Math.max(0, cur - page); break;
        case 'Enter': e.preventDefault(); copyAndOpen(true); return;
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

  /* 文字入力で行へ移動（続けて打った文字をつなげて先頭一致。1 秒空くと最初から） */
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

  /* ---------------- 検索 ---------------- */
  function runFilter(text) {
    if (!st || !formId) { return Promise.resolve(); }
    lastFilterText = text;
    filterPending = true;
    $('lbCoil').classList.add('pending');
    updateSearchUi();
    var fid = formId;
    return queue.push(function () {
      return UI.post('/api/coilmaster/' + fid + '/filter', { keyword: text }).then(function (r) {
        if (fid !== formId) { return; }
        st.lb1 = r.lb1;
        st.lb1_index = r.lb1_index;
        st.search_text = r.search_text;
        st.total = r.total;
        if (!queue.pending('filter')) { filterPending = false; }
        renderList('1');
        updateSearchUi();
      }, function (e) {
        if (!queue.pending('filter')) { filterPending = false; $('lbCoil').classList.remove('pending'); }
        throw e;
      });
    }, 'filter');
  }

  function onSearchChanged() {
    var text = $('txSearch').value;
    updateSearchUi();
    if (text === lastFilterText) { return; }
    runFilter(text);
  }

  function bindSearch() {
    var tx = $('txSearch');
    tx.addEventListener('compositionstart', function () { composing = true; });
    tx.addEventListener('compositionend', function () { composing = false; onSearchChanged(); });
    tx.addEventListener('input', function (e) {
      if (composing || e.isComposing) { updateSearchUi(); return; }
      onSearchChanged();
    });
    tx.addEventListener('keydown', function (e) {
      if (e.isComposing) { return; }
      if (e.key === 'Escape') { e.preventDefault(); clearSearch(); return; }
      if (e.key === 'ArrowDown' || e.key === 'Enter') {
        e.preventDefault();
        // 検索結果が届いてから、先頭行を選んで一覧へ移る
        queue.push(function () {
          if (!st.lb1.length) { return; }
          $('lbCoil').focus();
          if (st.lb1_index < 0) { select('1', 0, true); }
        });
      }
    });
    $('btn-clear').addEventListener('click', function () { clearSearch(); $('txSearch').focus(); });
  }

  function clearSearch() {
    $('txSearch').value = '';
    onSearchChanged();
  }

  /* ---------------- 詳細 ---------------- */
  function buildDetails() {
    var root = $('details');
    root.textContent = '';
    var pair = null;
    st.layout.forEach(function (sec) {
      var secEl = UI.el('section', { 'class': 'dsec dsec-' + sec.width + (sec.section === '指導書' ? ' dsec-note' : ''),
        'aria-label': sec.section });
      secEl.appendChild(UI.el('h3', { 'class': 'dsec-head' }, sec.section));
      var dl = UI.el('dl', { 'class': 'dlist' });
      sec.rows.forEach(function (r) {
        dl.appendChild(UI.el('dt', null, r.key));
        dl.appendChild(UI.el('dd', { id: r.label, 'class': 'dval' }));
      });
      secEl.appendChild(dl);
      if (sec.width === 'left' || sec.width === 'right') {
        if (!pair) { pair = UI.el('div', { 'class': 'dpair' }); root.appendChild(pair); }
        pair.appendChild(secEl);
      } else {
        pair = null;
        root.appendChild(secEl);
      }
    });
  }

  function renderDetail() {
    var has = !!st.summary;
    $('sel-empty').hidden = has;
    $('sel-main').hidden = !has;
    $('details').classList.toggle('is-empty', !has);
    if (has) {
      $('sel-nyu').textContent = st.summary.nyu || '（納入先名なし）';
      setTag('sel-yoto', st.summary.yoto, '用途');
      setTag('sel-kubun', st.summary.kubun, '外装形態区分');
      $('sel-no').textContent = st.summary.no || '—';
      $('btn-open').disabled = !st.summary.no;
      $('btn-copy').disabled = !st.summary.no;
      $('btn-open').title = st.url_hint;
    }
    Object.keys(st.captions || {}).forEach(function (label) {
      var e = $(label);
      if (!e) { return; }
      var v = has ? st.captions[label] : '';
      e.textContent = v === '' ? '—' : v;
      e.classList.toggle('blank', v === '');
    });
  }

  function setTag(id, value, label) {
    var e = $(id);
    e.textContent = value ? value : label + ' なし';
    e.classList.toggle('blank', !value);
    e.title = label;
  }

  /* ---------------- コピー・閲覧 ---------------- */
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

  function copyAndOpen(open) {
    if (!st || !st.summary || !formId) { return; }
    var text = st.summary.no || '';
    if (!text) { return; }
    var copied = copyByExecCommand(text);
    var win = null;
    if (open && !UI.desktop) {   // デスクトップ版は、いつものブラウザーで開く（下の open-target-url）
      try {
        win = window.open(st.target_url, '_blank');
        if (win) { try { win.opener = null; } catch (e) { /* noop */ } }
      } catch (e) { win = null; }
    }
    var fid = formId;
    queue.push(function () {
      return UI.post('/api/coilmaster/' + fid + '/url-click', {}).then(function (r) {
        var t = r.copy_text;
        var p = (copied && t === text) ? Promise.resolve(true) : copyAsync(t);
        return p.then(function (ok) {
          var opened = (!open || win) ? Promise.resolve(true)
            : UI.post('/api/system/open-target-url', {}).then(function (x) { return !!x.ok; }, function () { return false; });
          return opened.then(function (o) {
            UI.toast((ok ? '包装仕様書№「' + t + '」をコピーしました' : 'コピーできませんでした') +
              (open ? (o ? '。閲覧画面に貼り付けてください' : '／閲覧画面を開けませんでした') : ''));
          });
        });
      });
    });
  }

  /* ---------------- データの鮮度（古いデータを使い続けない） ---------------- */
  var freshTimer = null;
  var freshBusy = false;
  var hiddenAt = 0;
  var RETURN_MIN_MS = 60 * 1000;   // これ以上離れていて戻ったときは、変更があれば自動で読み直す
  var IDLE_AUTO_MS = 10 * 60 * 1000; // 表示したまま誰も操作していなければ、変更があれば自動で読み直す
  var lastInputAt = Date.now();
  ['pointerdown', 'keydown', 'wheel'].forEach(function (t) {
    document.addEventListener(t, function () { lastInputAt = Date.now(); }, { capture: true, passive: true });
  });

  function showFresh(text) {
    var b = $('fresh-banner');
    b.querySelector('.fresh-text').textContent = text;
    b.hidden = false;
  }
  function hideFresh() { $('fresh-banner').hidden = true; }

  function startFreshTimer() {
    var sec = (st && st.freshness_check_sec) || 0;
    if (freshTimer) { clearInterval(freshTimer); freshTimer = null; }
    if (sec > 0) { freshTimer = setInterval(function () { checkFreshness(false); }, sec * 1000); }
  }

  /* returning=true: 画面に戻った直後（自動で読み直してよい） */
  function checkFreshness(returning) {
    if (!formId || reopening || freshBusy || document.visibilityState === 'hidden') { return; }
    if (!st || !st.freshness_check_sec) { return; }
    freshBusy = true;
    UI.get('/api/coilmaster/' + formId + '/freshness').then(function (f) {
      freshBusy = false;
      var reasons = [];
      if (f.settings_changed) { reasons.push('データの場所・よく使う№の設定が変更されました'); }
      if (f.master_changed) { reasons.push('他の PC で包装仕様マスタが更新されました'); }
      if (f.date_changed) { reasons.push('日付が変わりました（' + String(f.loaded_at || '').slice(0, 10) + ' に読み込んだデータです）'); }
      if (!reasons.length) { hideFresh(); return; }
      if (returning || Date.now() - lastInputAt >= IDLE_AUTO_MS) {
        reopen(reasons[0] + '。最新のデータに更新しました', true);
        return;
      }
      showFresh(reasons.join('／') + '。');
    }, function (e) {
      freshBusy = false;
      if (e && e.code === 'form_not_found') { reopen('画面の状態が無くなっていたため、開き直しました（最新データを再読込）'); }
    });
  }

  /* ---------------- 起動・復帰 ---------------- */
  function onResume() {
    if (!formId) { return; }
    UI.get('/api/coilmaster/' + formId + '/state').then(function () { checkFreshness(true); }, function (e) {
      if (e.code === 'form_not_found') { reopen('サーバー側の画面状態が無くなっていたため、開き直しました（最新データを再読込）'); }
    });
  }

  document.addEventListener('DOMContentLoaded', function () {
    bindList('1');
    bindList('2');
    bindSearch();
    $('btn-open').addEventListener('click', function () { copyAndOpen(true); });
    $('btn-copy').addEventListener('click', function () { copyAndOpen(false); });
    $('btn-refresh').addEventListener('click', function () { reopen('最新のデータを読み込みました', true); });
    $('btn-fresh').addEventListener('click', function () { reopen('最新のデータを読み込みました', true); });
    document.addEventListener('visibilitychange', function () {
      if (document.visibilityState === 'hidden') { hiddenAt = Date.now(); return; }
      var away = hiddenAt ? Date.now() - hiddenAt : 0;
      hiddenAt = 0;
      checkFreshness(away >= RETURN_MIN_MS);
    });
    ConnectionMonitor.on('restart', function () {
      reopen('アプリ（サーバー）が再起動されたため、画面を開き直しました（最新データを再読込）');
    });
    ConnectionMonitor.on('resume', onResume);
    ConnectionMonitor.on('state', function (s) { if (s.connected) { onResume(); } });
    ConnectionMonitor.start();
    // 画面状態はタブを移っても使い続けるため、ページ移動では破棄しない（サーバー側で古いものから自動破棄）
    window.addEventListener('pageshow', function (e) { if (e.persisted) { onResume(); } });
    resumeOrOpen().then(function () { $('txSearch').focus(); });
  });
})();
