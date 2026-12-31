/* マスタ整備画面 */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var sheetId = null;
  var SHEET_KEY = 'maintenance.sheet';
  function rememberSheet(id) {
    sheetId = id;
    try { if (id) { sessionStorage.setItem(SHEET_KEY, id); } else { sessionStorage.removeItem(SHEET_KEY); } } catch (e) { /* noop */ }
    ConnectionMonitor.heartbeat('sheet');
  }
  var offset = 0;
  var limit = 200;
  var busy = false;

  function setBusy(on) {
    busy = on;
    ['btn-load', 'btn-delete', 'btn-clean', 'btn-reset', 'btn-save'].forEach(function (id) {
      $(id).disabled = on || (id !== 'btn-load' && !sheetId);
    });
  }

  function fail(e) {
    if (e && e.code === 'sheet_not_found') { rememberSheet(null); setBusy(false); }
    UI.showMessage({ kind: 'critical', title: 'マスタ整備', text: (e && e.message) || String(e) });
  }

  function renderInfo(info) {
    var dl = $('info');
    dl.textContent = '';
    var items = [
      ['ファイル', info.name], ['文字コード', info.encoding_label],
      ['行数（現在）', info.rows + ' 行（取込時 ' + info.original_rows + ' 行）'], ['列数', info.cols + ' 列']
    ];
    if (info.history && info.history.length) {
      items.push(['実行履歴', info.history.map(function (h) {
        return h.at + ' ' + ({ delete_rows: '条件削除・重複削除', clean93: '93列目の整形', reset: '取込直後に戻す' }[h.op] || h.op) +
          (h.exited_early ? '（対象行なし）' : '');
      }).join(' → ')]);
    }
    items.forEach(function (kv) { dl.appendChild(UI.el('dt', null, kv[0])); dl.appendChild(UI.el('dd', null, kv[1])); });
    dl.hidden = false;
  }

  function renderPreview(p) {
    offset = p.offset;
    limit = p.limit;
    var t = $('grid');
    t.textContent = '';
    var thead = UI.el('thead');
    var hr = UI.el('tr');
    hr.appendChild(UI.el('th', { 'class': 'rownum' }, '行'));
    p.columns.forEach(function (c) {
      var th = UI.el('th', { title: c.note || '' }, c.letter + '(' + c.index + ')');
      if (c.note) { th.className = 'hl'; }
      hr.appendChild(th);
    });
    thead.appendChild(hr);
    t.appendChild(thead);
    var tb = UI.el('tbody');
    p.rows.forEach(function (r) {
      var tr = UI.el('tr');
      tr.appendChild(UI.el('th', { 'class': 'rownum' }, String(r.row)));
      r.cells.forEach(function (v, i) {
        var td = UI.el('td', { title: v }, v);
        if (p.columns[i].note) { td.className = 'hl'; }
        tr.appendChild(td);
      });
      tb.appendChild(tr);
    });
    t.appendChild(tb);
    var to = Math.min(p.total, p.offset + p.rows.length);
    $('page-info').textContent = p.total ? (p.offset + 1) + '～' + to + ' 行 / 全 ' + p.total + ' 行' : 'データなし';
    $('btn-prev').disabled = p.offset <= 0;
    $('btn-next').disabled = to >= p.total;
  }

  function renderResult(r) {
    var box = $('result');
    box.textContent = '';
    var d = r.details || {};
    var div = UI.el('div', { 'class': 'result' + (r.exited_early ? ' warn' : '') });
    var lines = [];
    if (r.exited_early) {
      lines.push('処理する行がありませんでした（' + (r.op === 'clean93' ? '93' : '88') + '列目にデータがありません）。');
    } else if (r.op === 'delete_rows') {
      lines.push('条件による削除: ' + d.deleted.length + ' 行（88列目の最終行 = ' + d.last_row + '）');
      lines.push('88列目の重複による削除: ' + d.duplicates.length + ' 行');
      if (d.duplicates.length) { lines.push('※ ' + d.range_note); }
      d.deleted.slice(0, 200).forEach(function (x) {
        lines.push('  ' + x.row + '行目 [' + x.key + '] ' + x.reasons.join('・'));
      });
      if (d.deleted.length > 200) { lines.push('  …ほか ' + (d.deleted.length - 200) + ' 行'); }
      if (d.duplicates.length) { lines.push('  重複で削除した行（削除前の行番号）: ' + d.duplicates.slice(0, 200).join(', ')); }
    } else if (r.op === 'clean93') {
      lines.push('93列目の変更: ' + d.changes.length + ' セル（最終行 = ' + d.last_row + '）');
      d.changes.slice(0, 200).forEach(function (x) { lines.push('  ' + x.row + '行目: ' + x.before + '  →  ' + x.after); });
      if (d.changes.length > 200) { lines.push('  …ほか ' + (d.changes.length - 200) + ' セル'); }
    }
    div.textContent = lines.join('\n');
    box.appendChild(div);
  }

  function readFile(file) {
    return new Promise(function (resolve, reject) {
      var fr = new FileReader();
      fr.onload = function () {
        var bytes = new Uint8Array(fr.result);
        var bin = '';
        for (var i = 0; i < bytes.length; i += 0x8000) {
          bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
        }
        resolve(btoa(bin));
      };
      fr.onerror = function () { reject(new Error('ファイルを読み込めませんでした')); };
      fr.readAsArrayBuffer(file);
    });
  }

  function load() {
    var f = $('file').files[0];
    if (!f) { UI.showMessage({ kind: 'exclamation', title: 'マスタ整備', text: 'CSV ファイルを選択してください。' }); return; }
    setBusy(true);
    readFile(f).then(function (b64) {
      return UI.post('/api/maintenance/load', { filename: f.name, data_b64: b64 });
    }).then(function (r) {
      rememberSheet(r.info.sheet_id);
      renderInfo(r.info);
      renderPreview(r.preview);
      $('result').textContent = '';
      $('saved').textContent = '';
      setBusy(false);
    }, function (e) { setBusy(false); fail(e); });
  }

  function run(op) {
    if (!sheetId || busy) { return; }
    setBusy(true);
    UI.post('/api/maintenance/' + sheetId + '/run', { op: op }).then(function (r) {
      renderInfo(r.info);
      renderPreview(r.preview);
      renderResult(r);
      setBusy(false);
      UI.toast(r.message || '処理する行がありませんでした', 4000);
    }, function (e) { setBusy(false); fail(e); });
  }

  function reset() {
    if (!sheetId || busy) { return; }
    setBusy(true);
    UI.post('/api/maintenance/' + sheetId + '/reset', {}).then(function (r) {
      renderInfo(r.info);
      renderPreview(r.preview);
      $('result').textContent = '';
      setBusy(false);
    }, function (e) { setBusy(false); fail(e); });
  }

  function save() {
    if (!sheetId || busy) { return; }
    setBusy(true);
    UI.post('/api/maintenance/' + sheetId + '/save', {}).then(function (r) {
      setBusy(false);
      $('saved').textContent = '保存しました: ' + r.path + '（' + r.encoding_label + '）' +
        (r.warnings && r.warnings.length ? ' ※' + r.warnings.join(' ') : '');
    }, function (e) { setBusy(false); fail(e); });
  }

  function page(delta) {
    if (!sheetId) { return; }
    var next = Math.max(0, offset + delta * limit);
    UI.get('/api/maintenance/' + sheetId + '/preview?offset=' + next + '&limit=' + limit)
      .then(function (r) { renderPreview(r.preview); }, fail);
  }

  /* ---------------- 包装仕様表示で使うパス ---------------- */
  var savedPath = null;

  function showPath(p) {
    savedPath = p;
    $('db-folder').value = p.db_folder;
    $('db-file').value = p.db_file;
    $('db-table').textContent = p.table_name + (p.data_source === 'dump_file' ? '（開発用データで動作中）' : '');
    $('db-kind').textContent = (p.label || '') + ' ファイル（' + (p.extensions || []).join(' / ') + '）';
    markChanged();
  }

  function markChanged() {
    if (!savedPath) { return; }
    $('db-folder').classList.toggle('changed', $('db-folder').value !== savedPath.db_folder);
    $('db-file').classList.toggle('changed', $('db-file').value !== savedPath.db_file);
    noteDirty();
  }

  /* 場所・№を書き換えて、まだ保存していないか */
  function noteDirty() {
    ConnectionMonitor.setDirty(['db-folder', 'db-file', 'nos'].some(function (id) { return $(id).classList.contains('changed'); }));
  }

  function pathBody() { return { db_folder: $('db-folder').value, db_file: $('db-file').value }; }

  function pathMessage(text, kind) {
    var el = $('path-result');
    el.textContent = '';
    el.appendChild(UI.el('div', { 'class': 'result' + (kind === 'warn' ? ' warn' : '') }, text));
  }

  function testPath() {
    pathMessage('確認しています…');
    UI.post('/api/maintenance/db-path/test', pathBody()).then(function (r) {
      if (r.connected) {
        pathMessage('接続できました: ' + r.db_path + '\n' + r.rows + ' 件 / ' + r.fields + ' 項目（' + r.read_ms + ' ms）' +
          (r.warnings && r.warnings.length ? '\n注意: ' + r.warnings.join('、') : ''));
      } else {
        pathMessage('接続できません: ' + r.db_path + '\n' + (r.exists === null ? 'フォルダーが応答しません（ネットワークを確認）' : r.error), 'warn');
      }
    }, function (e) { pathMessage(e.message, 'warn'); });
  }

  function savePath() {
    var body = pathBody();
    if (savedPath) { body.before = { db_folder: savedPath.db_folder, db_file: savedPath.db_file }; }
    UI.post('/api/maintenance/db-path', body).then(function (r) {
      showPath(r);
      pathMessage('保存しました: ' + r.db_path + '\n（変更前: ' + r.before + '）\n包装仕様表示画面に戻ると、新しい場所から読み込みます。');
    }, function (e) {
      pathMessage(e.message, 'warn');
      if (e.code === 'config_conflict') {   // 他の人が先に変更 → 最新の設定を表示（入力した内容はメッセージに残す）
        var typed = body.db_folder + body.db_file;
        UI.get('/api/maintenance/db-path').then(function (p) {
          showPath(p);
          pathMessage(e.message + '\n現在の設定: ' + p.db_path + '\nあなたが入力した場所: ' + typed, 'warn');
        }, function () {});
      }
    });
  }

  /* ---------------- よく使う包装仕様書№ ---------------- */
  var savedNos = '';
  var savedNosRaw = null;

  function showNos(nos, raw) {
    savedNosRaw = raw === undefined ? null : raw;
    savedNos = nos.join('\n');
    $('nos').value = savedNos;
    $('nos').classList.remove('changed');
    noteDirty();
  }

  function checkNos() {
    var box = $('nos-check');
    box.innerHTML = '<p class="muted" style="padding:8px">確認しています…</p>';
    UI.post('/api/maintenance/filter-nos/check', { text: $('nos').value }).then(function (r) {
      var t = UI.el('table', { 'class': 'grid' });
      var head = UI.el('tr');
      ['№', '結果', '納入先名'].forEach(function (h) { head.appendChild(UI.el('th', null, h)); });
      var thead = UI.el('thead'); thead.appendChild(head); t.appendChild(thead);
      var tb = UI.el('tbody');
      var miss = 0;
      r.items.forEach(function (it) {
        var tr = UI.el('tr');
        tr.appendChild(UI.el('td', null, it.no));
        var td = UI.el('td');
        td.appendChild(UI.el('span', { 'class': 'badge ' + (it.found ? 'ok' : 'warn') }, it.found ? 'あり' : 'データに無い'));
        tr.appendChild(td);
        tr.appendChild(UI.el('td', null, it.nyu));
        tb.appendChild(tr);
        if (!it.found) { miss++; }
      });
      t.appendChild(tb);
      box.textContent = '';
      box.appendChild(t);
      $('nos-result').textContent = r.items.length + ' 件中 ' + (r.items.length - miss) + ' 件が右の一覧に出ます';
    }, function (e) { box.textContent = ''; box.appendChild(UI.el('div', { 'class': 'result warn' }, e.message)); });
  }

  function saveNos() {
    var body = { text: $('nos').value };
    if (savedNosRaw !== null) { body.before = { filter_nos: savedNosRaw }; }
    UI.post('/api/maintenance/filter-nos', body).then(function (r) {
      showNos(r.nos, r.raw);
      $('nos-result').textContent = r.nos.length + ' 件を保存しました。包装仕様表示画面に戻ると反映されます。';
    }, function (e) {
      $('nos-result').textContent = e.message;
      if (e.code === 'config_conflict') {
        UI.showMessage({ kind: 'exclamation', title: 'よく使う包装仕様書№',
          text: e.message + '\n\nあなたが入力した内容:\n' + body.text }).then(function () {
          UI.get('/api/maintenance/filter-nos').then(function (r) { showNos(r.nos, r.raw); }, function () {});
        });
      }
    });
  }

  document.addEventListener('DOMContentLoaded', function () {
    ConnectionMonitor.start();
    UI.get('/api/maintenance/filter-nos').then(function (r) { showNos(r.nos, r.raw); }, function () {});
    $('nos').addEventListener('input', function () { $('nos').classList.toggle('changed', $('nos').value !== savedNos); noteDirty(); });
    $('btn-nos-check').addEventListener('click', checkNos);
    $('btn-nos-save').addEventListener('click', saveNos);
    $('btn-nos-reset').addEventListener('click', function () { $('nos').value = savedNos; $('nos').classList.remove('changed'); noteDirty(); });
    UI.get('/api/maintenance/db-path').then(showPath, function () {});
    $('db-folder').addEventListener('input', markChanged);
    $('db-file').addEventListener('input', markChanged);
    $('btn-path-test').addEventListener('click', testPath);
    $('btn-path-save').addEventListener('click', savePath);
    $('btn-path-reset').addEventListener('click', function () { if (savedPath) { showPath(savedPath); $('path-result').textContent = ''; } });
    $('btn-load').addEventListener('click', load);
    $('btn-delete').addEventListener('click', function () { run('delete_rows'); });
    $('btn-clean').addEventListener('click', function () { run('clean93'); });
    $('btn-reset').addEventListener('click', reset);
    $('btn-save').addEventListener('click', save);
    $('btn-folder').addEventListener('click', function () {
      UI.post('/api/maintenance/open-folder', {}).then(function (r) {
        if (!r.ok) { UI.toast('フォルダーを開けませんでした: ' + r.folder); }
      }, fail);
    });
    $('btn-prev').addEventListener('click', function () { page(-1); });
    $('btn-next').addEventListener('click', function () { page(1); });
    UI.get('/api/maintenance/settings').then(function (s) {
      $('outdir').textContent = '保存先: ' + s.output_dir;
    }, function () {});
    setBusy(false);
    // タブを移って戻ったときは、取り込んだデータをそのまま表示する
    var saved = null;
    try { saved = sessionStorage.getItem(SHEET_KEY); } catch (e) { saved = null; }
    if (saved) {
      UI.get('/api/maintenance/' + saved + '/info').then(function (r) {
        rememberSheet(saved);
        renderInfo(r.info);
        renderPreview(r.preview);
        setBusy(false);
      }, function () { rememberSheet(null); });
    }
  });
})();
