// 本物のブラウザ(Windows では Edge)で、裏に回したタブの休止・画面を閉じたあとの終了・起動直後の停止を確かめる。
//   node e2e/life.js <exe> [sleep|close|unsaved|stop ...]   部分を省くと全部
// Playwright は「いつも表に出ている」ように見せかけるので使わず、確認用の口(CDP)だけを使う。データはすべて架空。
// 閉じてから終わるまでの長さは、設定(auto_exit_idle_minutes)を 30 秒に縮めて試す。
'use strict';
const fs = require('fs'), os = require('os'), path = require('path');
const { spawn, spawnSync } = require('child_process');
const [, , exeArg, ...parts] = process.argv;
const part = name => !parts.length || parts.includes(name);
const repo = path.join(__dirname, '..'), win = process.platform === 'win32';
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'coil life ')), app = path.join(tmp, 'app');
fs.mkdirSync(path.join(app, 'config'), { recursive: true });
const exe = path.join(app, path.basename(exeArg));
fs.copyFileSync(exeArg, exe); fs.chmodSync(exe, 0o755);
for (const f of fs.readdirSync(path.join(repo, 'config'))) fs.copyFileSync(path.join(repo, 'config', f), path.join(app, 'config', f));
const edit = (name, f) => { const p = path.join(app, 'config', name), v = JSON.parse(fs.readFileSync(p, 'utf8')); f(v); fs.writeFileSync(p, JSON.stringify(v, null, 2)); };
const IDLE = 30, FREEZE = Number(process.env.FREEZE_SEC || 305);
edit('app_config.json', v => Object.assign(v.monitor, { auto_exit_idle_minutes: IDLE / 60, resume_grace_sec: 5, foreground_timeout_sec: 45 }));
fs.copyFileSync(path.join(repo, 'core/tests/golden/sample.tsv'), path.join(tmp, 'sample.tsv'));
edit('coilmaster.json', v => Object.assign(v, { data_source: 'dump_file', dump_file: path.join(tmp, 'sample.tsv'), filter_nos: '9a0007', target_url: 'about:blank' }));
const env = Object.assign({}, process.env, { APP_LOCAL_BASE: path.join(tmp, 'local'), COIL_QUIET: '1' });
delete env.LAUNCHER_CONTRACT_TEST_BUSY;

let n = 0, bad = 0;
const check = (name, ok, detail) => { n++; if (!ok) bad++; console.log((ok ? '[OK] ' : '[NG] ') + name + (detail === undefined ? '' : ' : ' + detail)); };
const sleep = ms => new Promise(r => setTimeout(r, ms));
async function until(f, ms = 20000) { const end = Date.now() + ms; for (;;) { try { const v = await f(); if (v) return v; } catch (e) { /* まだ */ } if (Date.now() > end) return false; await sleep(200); } }
const run = (...a) => { const at = Date.now(), r = spawnSync(exe, a, { env, encoding: 'utf8', timeout: 60000 }); return { code: r.status, out: (r.stdout || '').trim(), sec: (Date.now() - at) / 1000 }; };
const stopped = r => `${r.code} / ${r.sec.toFixed(1)} 秒 / ${r.out}`;
async function start(mode = 'browser') {
  const c = spawn(exe, (mode === 'browser' ? ['--browser'] : []).concat(['--launcher-protocol', '1']), { env, cwd: tmp });
  let text = '';
  c.stdout.on('data', d => { text += d; });
  c.gone = new Promise(r => c.on('exit', code => { c.code = code; c.at = Date.now(); r(code); }));
  const ev = await until(() => text.split('\n').filter(l => l.endsWith('}')).map(l => JSON.parse(l)).find(e => e.event === 'ready'), 60000);
  if (!ev) throw new Error('ready が届かない: ' + text);
  c.url = ev.url;
  return c;
}
const alive = c => c.code === undefined;
const clients = async c => (await (await fetch(c.url + 'api/status')).json()).monitor_status.clients;

// ---------------------------------------------------------------------- ブラウザ
const PORT = 19333, cdp = p => `http://127.0.0.1:${PORT}${p}`;
const edge = ['C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', 'C:/Program Files/Microsoft/Edge/Application/msedge.exe', process.env.BROWSER_EXE || '/opt/pw-browsers/chromium'].find(p => fs.existsSync(p));
let browser, profile = 0;
async function openBrowser() {
  browser = spawn(edge, [`--remote-debugging-port=${PORT}`, '--remote-allow-origins=*', `--user-data-dir=${path.join(tmp, 'profile' + ++profile)}`, '--no-first-run', '--no-default-browser-check', ...(win ? [] : ['--no-sandbox']), 'about:blank'], { stdio: 'ignore' });
  if (!await until(() => fetch(cdp('/json/version')).then(r => r.ok), 60000)) throw new Error('ブラウザが開かない');
}
const openTab = async url => (await fetch(cdp('/json/new?' + encodeURIComponent(url)), { method: 'PUT' })).json();
const closeTab = t => fetch(cdp('/json/close/' + t.id));
async function attach(t) {
  const ws = new WebSocket(t.webSocketDebuggerUrl), wait = new Map();
  let id = 0;
  await new Promise((ok, ng) => { ws.onopen = ok; ws.onerror = ng; });
  ws.onmessage = m => { const d = JSON.parse(m.data), f = wait.get(d.id); if (f) { wait.delete(d.id); f(d); } };
  const send = (method, params = {}) => new Promise(ok => { wait.set(++id, ok); ws.send(JSON.stringify({ id, method, params })); });
  return { send, close: () => ws.close(), eval: async x => { const r = await send('Runtime.evaluate', { expression: x, awaitPromise: true, returnByValue: true }); if (r.error || r.result.exceptionDetails) throw new Error(JSON.stringify(r)); return r.result.result.value; } };
}
const ROWS = "document.querySelectorAll('#lbCoil .lb-row').length";
const shown = (p, x) => until(() => p.eval(x), 20000);

(async () => {
  await openBrowser();
  console.log('ブラウザ: ' + (await (await fetch(cdp('/json/version'))).json()).Browser);

  // ---- 1. 裏に回して休ませる
  let c, p, at, r;
  if (part('sleep')) {
    c = await start();
    const tab = await openTab(c.url);
    await until(async () => (await clients(c))[0].state === 'active');
    await openTab('about:blank'); // 前に別のタブ
    check('裏に回ったことが伝わる', await until(async () => (await clients(c))[0].state === 'background'));
    // まずブラウザ自身が休ませるのを待ち(Actions では方針で 30 秒に縮めてある)、休まなければ同じ休止を命じる
    const slept = () => clients(c).then(l => l[0].recent_events.some(e => e.endsWith(' freeze')));
    const own = win && await until(slept, 150000);
    if (!own) { p = await attach(tab); await p.send('Page.setWebLifecycleState', { state: 'frozen' }); }
    check('タブが休んだ', await until(slept), own ? 'ブラウザ自身の休止' : '確認用の口からの休止');
    let most = 0;
    for (const end = Date.now() + FREEZE * 1000; Date.now() < end && alive(c); await sleep(5000)) most = Math.max(most, (await clients(c))[0].silence_sec);
    check(`${FREEZE} 秒休ませても終わらない`, alive(c));
    check('その間、合図は本当に止まっていた', most > FREEZE * 0.8, most + ' 秒');
    if (p) await p.send('Page.setWebLifecycleState', { state: 'active' });
    await fetch(cdp('/json/activate/' + tab.id));
    check('戻すと、表の画面に戻る', await until(async () => (await clients(c))[0].state === 'active'));
    p = p || await attach(tab);
    const before = await p.eval("document.getElementById('asof') ? document.getElementById('asof').textContent : ''");
    check('戻したあとも使える', await shown(p, `document.getElementById('conn').dataset.state === 'ok' && ${ROWS} > 0`), before);
    check('戻したあとの問い合わせに答える', await p.eval("fetch('/api/health').then(r => r.json()).then(j => j.ready)") === true);

    p.close();
    run('--stop'); await c.gone;
  }

  // ---- 2. 2 つ開いて 1 つ閉じる / 再読み込み / 「戻る」
  if (part('close')) {
    c = await start();
    const tab1 = await openTab(c.url);
    await until(async () => (await clients(c)).length === 1);
    const tab2 = await openTab(c.url);
    check('2 つ目を数える', await until(async () => (await clients(c)).length === 2));
    await closeTab(tab1);
    check('1 つ閉じると 1 つになる', await until(async () => (await clients(c)).length === 1));
    await sleep((IDLE + 15) * 1000);
    check('1 つ残っていれば終わらない', alive(c) && (await clients(c)).length === 1, JSON.stringify(await clients(c).catch(() => null)));
    p = await attach(tab2);
    await p.eval('location.reload()');
    await sleep(3000);
    check('再読み込みした画面は 1 つと数える', await until(async () => { const l = await clients(c); return l.length === 1 && l[0].state === 'active'; }));
    await p.eval("location.href = '/system'");
    await until(async () => (await clients(c))[0].page === '/system');
    await sleep(1000);
    check('別のページへ移ると 1 つと数える', (await clients(c)).length === 1, JSON.stringify((await clients(c)).map(x => [x.page, x.state])));
    await p.eval('history.back()');
    check('「戻る」で戻った画面は開いていると数える', await until(async () => { const l = await clients(c); return l.length === 1 && l[0].page === '/' && l[0].state === 'active'; }), JSON.stringify((await clients(c)).map(x => [x.page, x.state])));
    await sleep((IDLE + 15) * 1000);
    check('戻った画面があれば終わらない', alive(c));

    // ---- 3. 閉じると決めた長さで終わる
    const ends = async (what, at) => {
      await Promise.race([c.gone, sleep((IDLE + 40) * 1000)]);
      const sec = alive(c) ? '終わらない' : ((c.at - at) / 1000).toFixed(1) + ' 秒';
      check(what, !alive(c) && c.code === 0 && c.at - at >= (IDLE - 1) * 1000, sec);
      if (alive(c)) { console.log(JSON.stringify(await clients(c))); run('--stop', '--force'); await c.gone; }
    };
    p.close();
    at = Date.now();
    await closeTab(tab2);
    await ends(`最後のタブを閉じると ${IDLE} 秒で終わる`, at);

    c = await start();
    await openTab(c.url);
    await until(async () => (await clients(c)).length === 1);
    at = Date.now();
    if (win) spawnSync('taskkill', ['/PID', String(browser.pid)]); // /F なし = 窓の × と同じ合図
    else { const b = await attach(await (await fetch(cdp('/json/version'))).json()); b.send('Browser.close'); }
    check('ブラウザが閉じた', await until(() => browser.exitCode !== null || browser.signalCode !== null));
    await ends(`ブラウザの窓を × で閉じると ${IDLE} 秒で終わる`, at);

    await openBrowser();
  }

  // ---- 4. 保存していない整備を残して閉じても、勝手に終わらない
  if (part('unsaved')) {
    c = await start();
    const t4 = await openTab(c.url + 'maintenance');
    await until(async () => (await clients(c)).length === 1);
    p = await attach(t4);
    const golden = JSON.parse(fs.readFileSync(path.join(repo, 'core/tests/golden/http_dump_file.json'), 'utf8'));
    const load = golden.find(s => s.do === 'http' && s.path.endsWith('/load') && (s.raw || '').includes('u:8.TXT')).raw;
    const sheet = await p.eval(`(async () => {
      const post = (u, b) => fetch(u, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: b }).then(r => r.json());
      const id = (await post('/api/maintenance/load', ${JSON.stringify(load)})).info.sheet_id;
      await post('/api/maintenance/' + id + '/run', '{"op":"delete_rows"}');
      sessionStorage.setItem('maintenance.sheet', id); await ConnectionMonitor.heartbeat('sheet'); return id; })()`);
    check('未保存の --stop は 3', run('--stop').code === 3, sheet);
    p.close();
    await closeTab(t4);
    await until(async () => (await clients(c)).length === 0);
    await sleep((IDLE + 15) * 1000);
    check('未保存のまま閉じても勝手に終わらない', alive(c));
    run('--stop', '--force'); await c.gone;

  }

  // ---- 5. 起動した直後(マスタの読込中)の停止。ほかのソフトが DB を握っていて読込が長引く形で試す
  if (part('stop')) {
    const { DatabaseSync } = require('node:sqlite');
    const file = path.join(tmp, 'busy.sqlite3'), db = new DatabaseSync(file);
    db.exec('CREATE TABLE t(a TEXT); INSERT INTO t VALUES(1); BEGIN EXCLUSIVE');
    edit('coilmaster.json', v => Object.assign(v, { data_source: 'sqlite', db_folder: tmp + path.sep, db_file: 'busy.sqlite3', table_name: 't' }));
    const reading = async what => {
      check(what + ': 読込中になっている', await until(() => JSON.parse(run('--status').out).state === 'busy', 15000));
      const r = run('--stop');
      check(what + ': 読込中に止められる(10 秒以内)', r.code === 0 && r.sec < 12, stopped(r));
      await c.gone;
    };
    c = await start();
    await openTab(c.url);
    await reading('ブラウザ版');
    c = await start();
    await openTab(c.url);
    r = run('--stop');
    check('ブラウザ版: 画面を開いた瞬間でも止められる', r.code === 0, stopped(r)); await c.gone;
    if (win) {
      c = await start('desktop');
      await reading('窓の版');
      for (const wait of [0, 300, 1500]) {
        const child = spawn(exe, ['--launcher-protocol', '1'], { env, cwd: tmp, stdio: 'ignore' });
        const gone = new Promise(x => child.on('exit', x));
        await until(() => JSON.parse(run('--status').out).state !== 'stopped');
        await sleep(wait);
        r = run('--stop');
        check(`窓の版: 起動して ${wait} ミリ秒で止められる`, r.code === 0, stopped(r));
        await gone;
      }
      db.exec('ROLLBACK');
      c = await start('desktop');
      await until(() => JSON.parse(run('--status').out).state === 'ready');
      const show = k => spawnSync('powershell', ['-NoProfile', '-Command', `$t = Add-Type -PassThru -Name W -Namespace U -MemberDefinition '[DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);'; $h = (Get-Process -Id ${c.pid}).MainWindowHandle; if ($h -eq 0) { exit 9 }; [void]$t::ShowWindow($h, ${k})`]).status;
      const min = show(6);
      await sleep(5000);
      const back = show(9);
      r = run('--stop');
      check('窓の版: 最小化から戻した直後に止められる', r.code === 0 && min === 0 && back === 0, stopped(r) + ` (${min},${back})`);
      await c.gone;
    }
    db.close();
  }
  if (win) spawnSync('taskkill', ['/PID', String(browser.pid), '/T', '/F']); else browser.kill();
  console.log(`${n} 項目中 ${bad} 件が不合格`);
  await sleep(1000);
  try { fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 20, retryDelay: 500 }); } catch (e) { console.log('作業フォルダが残りました: ' + e.code); }
  process.exit(bad ? 1 : 0);
})().catch(e => { console.error(e); run('--stop', '--force'); if (browser) browser.kill(); process.exit(1); });
