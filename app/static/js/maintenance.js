/* マスタ整備画面 */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var sheetId = null;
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
    if (e && e.code === 'sheet_not_found') { sheetId = null; setBusy(false); }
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
          (h.exited_early ? '（対象行なしで終了）' : '');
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
      lines.push('対象行がないため処理せず終了しました（VBA と同じく完了メッセージは表示しません）。最終行=' + d.last_row);
    } else if (r.op === 'delete_rows') {
      lines.push('条件による削除: ' + d.deleted.length + ' 行（88列目の最終行 = ' + d.last_row + '）');
      lines.push('88列目の重複による削除: ' + d.duplicates.length + ' 行（削除後の最終行 = ' + d.last_row_after_delete + '）');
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
      sheetId = r.info.sheet_id;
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
      if (r.message) { return UI.showMessage({ kind: 'information', title: 'Microsoft Excel', text: r.message }); }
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

  document.addEventListener('DOMContentLoaded', function () {
    ConnectionMonitor.start();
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
      $('outdir').textContent = '保存先: ' + s.output_dir + '　／　文字列処理: ' + s.engine.engine +
        '（StrConv=' + s.engine.strconv_mode + '）';
    }, function () {});
    setBusy(false);
  });
})();
