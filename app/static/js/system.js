/* 状態画面 */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var SUPPRESS = { background_client: 'バックグラウンドの画面あり', resume_grace: '復帰直後の猶予中', jobs_running: '処理実行中' };
  var STATE = { active: '表示中', background: 'バックグラウンド', lost: '心拍途絶' };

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
        ['アプリ配置', s.app_root], ['ログ', s.paths.logs], ['作業フォルダー', s.paths.work]
      ]);
      var m = s.monitor_status;
      kv($('monitor'), [
        ['接続中（表示中＋バックグラウンド）', String(m.present)],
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

  document.addEventListener('DOMContentLoaded', function () {
    ConnectionMonitor.start();
    refresh();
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
