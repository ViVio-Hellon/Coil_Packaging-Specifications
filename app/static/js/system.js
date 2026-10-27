/* 状態画面 */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var SUPPRESS = { background_client: 'バックグラウンドの画面あり', silent_client: '応答が途絶えた画面あり（閉じた合図なし）',
    resume_grace: '復帰直後の猶予中', jobs_running: '処理実行中' };
  var STATE = { active: '表示中', background: 'バックグラウンド', lost: '応答途絶（開いているとみなす）' };

  function kv(dl, items) {
    dl.textContent = '';
    items.forEach(function (x) { dl.appendChild(UI.el('dt', null, x[0])); dl.appendChild(UI.el('dd', null, x[1])); });
  }

  function table(t, headers, rows) {
    t.textContent = '';
    var thead = UI.el('thead');
    var tr = UI.el('tr');
    headers.forEach(function (h) { tr.appendChild(UI.el('th', null, h)); });
    thead.appendChild(tr);
    t.appendChild(thead);
    var tb = UI.el('tbody');
    rows.forEach(function (r) {
      var row = UI.el('tr');
      r.forEach(function (v) { row.appendChild(UI.el('td', { title: v }, v)); });
      tb.appendChild(row);
    });
    t.appendChild(tb);
  }

  function refresh() {
    UI.get('/api/status').then(function (s) {
      kv($('health'), [
        ['アプリ', s.app_name + ' ' + s.version], ['PID', String(s.pid)], ['URL', location.origin + '/'],
        ['起動日時', s.started_at], ['Python', s.python + '（' + s.python_version + '）'],
        ['アプリ配置', s.app_root], ['作業フォルダー', s.paths.work]
      ]);
      var m = s.monitor_status;
      kv($('monitor'), [
        ['接続中（表示中＋バックグラウンド）', String(m.present)],
        ['応答が途絶えた画面', m.silent ? m.silent + '（閉じた合図が無いため、最長 ' + Math.round(m.silent_client_hold_sec / 3600) + ' 時間は開いているとみなす）' : 'なし'],
        ['自動終了', m.auto_exit_enabled ? ('有効（接続なしが ' + m.auto_exit_idle_minutes + ' 分続いたら停止）') : '無効'],
        ['接続なしの継続時間', m.present ? '－' : Math.round(m.idle_sec) + ' 秒'],
        ['自動終了の抑制', m.suppress.length ? m.suppress.map(function (x) { return SUPPRESS[x] || x; }).join('、') : 'なし'],
        ['復帰猶予の残り', m.grace_remaining_sec ? Math.round(m.grace_remaining_sec) + ' 秒' : 'なし'],
        ['実行中の処理', m.jobs.length ? m.jobs.map(function (j) { return j.name; }).join('、') : 'なし']
      ]);
      table($('clients'), ['ID', '画面', '状態', '最終受信', '無通信(秒)', 'バックグラウンド開始', '最後のイベント'],
        m.clients.map(function (c) {
          var me = c.client_id === ConnectionMonitor.clientId() ? '（この画面）' : '';
          return [c.client_id.slice(0, 8) + me, c.page, STATE[c.state] || c.state, c.last_seen, String(c.silence_sec),
            c.background_since || '', c.last_event];
        }));
      table($('events'), ['日時', '種類', '内容'], m.events.slice().reverse().map(function (e) {
        var d = Object.keys(e).filter(function (k) { return k !== 'at' && k !== 'kind'; })
          .map(function (k) { return k + '=' + e[k]; }).join(' ');
        return [e.at, e.kind, d];
      }));
    }, function () { /* 接続監視側で表示 */ });
  }

  /* ---------------- ログ ---------------- */
  var WHERE = { shared: '出力パス', local: 'この端末', legacy: '前の場所' };
  var selectedLog = null;

  function whereBadge(w) { return UI.el('span', { 'class': 'where ' + w }, WHERE[w] || w); }

  function sizeText(n) { return n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB'; }

  function loadLogs() {
    var all = $('log-allpc').checked ? '1' : '0';
    UI.get('/api/system/logs?all_pc=' + all).then(function (r) {
      var st = r.status;
      kv($('logstat'), [
        ['ツールID・PC 名', st.tool_id + ' ／ ' + st.pc],
        ['ログの出力パス', st.output_dir || '（未設定。この端末のローカルに書きます）'],
        ['いま書いている場所', (st.using === 'shared' ? '出力パス: ' : 'この端末: ') + st.current_dir],
        ['出力パスに書けない理由', st.last_error || 'なし'],
        ['この端末のローカル', st.local_dir],
        ['前の場所（読むだけ）', st.legacy_dir],
        ['保存期間', st.retention_days ? st.retention_days + ' 日（この端末のファイルだけ片付け）' : '消さない']
      ]);
      var t = $('logfiles');
      t.textContent = '';
      var head = UI.el('tr');
      ['場所', 'ファイル', '種類', 'PC', '更新', '大きさ', ''].forEach(function (h) { head.appendChild(UI.el('th', null, h)); });
      var thead = UI.el('thead'); thead.appendChild(head); t.appendChild(thead);
      var tb = UI.el('tbody');
      r.files.forEach(function (f) {
        var tr = UI.el('tr', f.id === selectedLog ? { 'class': 'sel' } : null);
        var td0 = UI.el('td'); td0.appendChild(whereBadge(f.where)); tr.appendChild(td0);
        tr.appendChild(UI.el('td', { title: f.name }, f.name));
        tr.appendChild(UI.el('td', null, f.kind || '業務'));
        tr.appendChild(UI.el('td', null, f.pc));
        tr.appendChild(UI.el('td', null, f.updated));
        tr.appendChild(UI.el('td', null, sizeText(f.size)));
        var td = UI.el('td');
        var b = UI.el('button', { type: 'button', 'class': 'btn' }, '表示');
        b.addEventListener('click', function () { viewLog(f.id, f.name); });
        td.appendChild(b);
        tr.appendChild(td);
        tb.appendChild(tr);
      });
      if (!r.files.length) {
        var tr = UI.el('tr'); var td = UI.el('td', { colspan: '7' }, 'ログはまだありません'); tr.appendChild(td); tb.appendChild(tr);
      }
      t.appendChild(tb);
    }, function (e) { $('logview-head').textContent = e.message; });
  }

  function viewLog(id, name) {
    selectedLog = id;
    var q = $('log-q').value.trim();
    UI.get('/api/system/logs/view?id=' + encodeURIComponent(id) + '&lines=800' + (q ? '&q=' + encodeURIComponent(q) : ''))
      .then(function (r) {
        $('logview-head').textContent = r.name + '（' + (WHERE[r.where] || r.where) + '）' +
          (q ? '\u3000「' + q + '」を含む行 ' + r.total + ' 件' : '\u3000全 ' + r.total + ' 行') +
          (r.truncated ? '・最後の ' + r.lines.length + ' 行を表示' : '');
        var pre = $('logview');
        pre.textContent = r.lines.join('\n') || '（該当する行はありません）';
        pre.scrollTop = pre.scrollHeight;
        loadLogs();
      }, function (e) { $('logview-head').textContent = e.message; });
  }

  function searchLogs() {
    var q = $('log-q').value.trim();
    if (!q) { $('log-q').focus(); return; }
    var all = $('log-allpc').checked ? '1' : '0';
    UI.get('/api/system/logs/search?q=' + encodeURIComponent(q) + '&days=' + $('log-days').value + '&all_pc=' + all)
      .then(function (r) {
        selectedLog = null;
        $('logview-head').textContent = '「' + r.q + '」を含む行 ' + r.hits.length + ' 件' + (r.truncated ? '（多いため最初の 300 件）' : '') + '（新しい順）';
        $('logview').textContent = r.hits.map(function (h) { return '[' + h.file + '] ' + h.line; }).join('\n') || '（見つかりませんでした）';
        $('logview').scrollTop = 0;
      }, function (e) { $('logview-head').textContent = e.message; });
  }

  document.addEventListener('DOMContentLoaded', function () {
    ConnectionMonitor.start();
    refresh();
    loadLogs();
    $('btn-log-refresh').addEventListener('click', loadLogs);
    $('log-allpc').addEventListener('change', loadLogs);
    $('btn-log-search').addEventListener('click', searchLogs);
    $('log-q').addEventListener('keydown', function (e) { if (e.key === 'Enter') { searchLogs(); } });
    setInterval(function () { if (document.visibilityState === 'visible') { refresh(); } }, 10000);
    ConnectionMonitor.on('resume', refresh);
    $('btn-stop').addEventListener('click', function () {
      if (!window.confirm('アプリ（サーバー）を停止します。開いているすべての画面が使えなくなります。よろしいですか？')) { return; }
      UI.post('/api/shutdown', { confirm: true }).then(function () {
        UI.showMessage({ kind: 'information', title: '停止', text: '停止しました。再開するときは Start.vbs を実行してください。' });
      }, function (e) {
        UI.showMessage({ kind: 'exclamation', title: '停止', text: e.message });
      });
    });
  });
})();
