// 作った exe を起動し、画面を人と同じように操作して確かめる(データはすべて架空)。
//   node e2e/screen.js <exe> browser    ブラウザ版(--browser)
//   node e2e/screen.js <exe> desktop    デスクトップ版の窓(Windows だけ。WebView2 の確認用の口を使う)
// exe は config\ と同じフォルダに置いてあるものとして、作業用の写しで動かす。実データ・共有フォルダには触らない。
'use strict';
const fs = require('fs'), os = require('os'), path = require('path'), http = require('http');
const { spawn, spawnSync } = require('child_process');
const pw = (() => { try { return require('playwright'); } catch (e) { return require('playwright-core'); } })();
const [, , exeArg, mode] = process.argv;
const repo = path.join(__dirname, '..');
const win = process.platform === 'win32';
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'coil e2e '));
const app = path.join(tmp, 'アプリ (試験)'), local = path.join(tmp, 'local');
fs.mkdirSync(path.join(app, 'config'), { recursive: true });
fs.mkdirSync(path.join(tmp, 'data'));
const exe = path.join(app, path.basename(exeArg));
fs.copyFileSync(exeArg, exe);
fs.chmodSync(exe, 0o755);
for (const f of fs.readdirSync(path.join(repo, 'config'))) fs.copyFileSync(path.join(repo, 'config', f), path.join(app, 'config', f));
const golden = JSON.parse(fs.readFileSync(path.join(repo, 'core/tests/golden/http_dump_file.json'), 'utf8'));
const load = JSON.parse(golden.find(s => s.do === 'http' && s.path.endsWith('/load') && (s.raw || '').includes('u:8.TXT')).raw);
const csv = path.join(tmp, 'u8.csv');
fs.writeFileSync(csv, Buffer.from(load.data_b64, 'base64'));
// 期待する保存結果: 条件削除だけをしたもの(前の版が保存したファイルそのもの)
const wantSaved = golden.filter(s => s.do === 'saved').flatMap(s => s.files).find(f => f[0] === 'u_8_整備済_<ts>.csv')[1];
fs.copyFileSync(path.join(repo, 'core/tests/golden/sample.tsv'), path.join(tmp, 'data', 'sample.tsv'));
const coilFile = path.join(app, 'config/coilmaster.json');
const coil = JSON.parse(fs.readFileSync(coilFile, 'utf8'));
Object.assign(coil, { data_source: 'dump_file', dump_file: path.join(tmp, 'data', 'sample.tsv'), filter_nos: '9a0007,9a0014,9z9999', target_url: 'about:blank#x', db_folder: 'C:\\試験\\', db_file: 'x.sqlite3' });
fs.writeFileSync(coilFile, JSON.stringify(coil, null, 2) + '\n');
const env = Object.assign({}, process.env, { APP_LOCAL_BASE: local, COIL_QUIET: '1' });
delete env.LAUNCHER_CONTRACT_TEST_BUSY;
const PORT = 19222;
if (mode === 'desktop') env.WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS = '--remote-debugging-port=' + PORT;

let n = 0, bad = 0;
function check(name, ok, detail) { n++; if (!ok) bad++; console.log((ok ? '[OK] ' : '[NG] ') + name + (ok || detail === undefined ? '' : ' : ' + detail)); }
const run = (...a) => { const r = spawnSync(exe, a, { env, encoding: 'utf8', timeout: 60000 }); return { code: r.status, out: (r.stdout || '').trim() }; };
const sleep = ms => new Promise(r => setTimeout(r, ms));
async function until(f, ms = 15000) { const end = Date.now() + ms; for (;;) { try { const v = await f(); if (v) return v; } catch (e) { if (Date.now() > end) throw e; } if (Date.now() > end) return false; await sleep(150); } }
const getJson = url => new Promise((ok, ng) => http.get(url, r => { let t = ''; r.on('data', d => t += d); r.on('end', () => { try { ok(JSON.parse(t)); } catch (e) { ng(e); } }); }).on('error', ng));

function start() {
  const child = spawn(exe, (mode === 'browser' ? ['--browser'] : []).concat(['--launcher-protocol', '1']), { env, cwd: tmp });
  child.lines = [];
  let rest = '';
  child.stdout.on('data', d => { rest += d; const p = rest.split('\n'); rest = p.pop(); p.filter(Boolean).forEach(l => child.lines.push(JSON.parse(l))); });
  child.stderr.on('data', d => process.stderr.write(d));
  child.exited = new Promise(r => child.on('exit', c => { child.code = c; r(c); }));
  return child;
}

(async () => {
  let child = start();
  let page, browser;
  const ready = await until(() => child.lines.find(l => l.event === 'ready'), 60000);
  check('ready が届く', !!ready, JSON.stringify(child.lines));
  if (mode === 'browser') {
    browser = await pw.chromium.launch(win ? { channel: 'msedge' } : {});
    page = await (await browser.newContext({ viewport: { width: 1280, height: 860 } })).newPage();
    await page.goto(ready.url);
  } else {
    await until(() => getJson(`http://127.0.0.1:${PORT}/json/version`), 60000).catch(e => {
      const q = spawnSync('powershell', ['-NoProfile', '-Command', "Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'webview2|Coil' } | ForEach-Object { $_.ProcessId.ToString() + ' ' + $_.CommandLine }"], { encoding: 'utf8' });
      console.log('exe:', child.code, JSON.stringify(child.lines), '\n' + q.stdout);
      throw e;
    });
    browser = await pw.chromium.connectOverCDP(`http://127.0.0.1:${PORT}`);
    page = await until(() => browser.contexts()[0].pages().find(p => p.url().includes('app.localhost')));
  }
  const errors = [];
  page.on('pageerror', e => errors.push(String(e)));
  const text = s => page.locator(s).innerText();
  const go = async p => { await page.click(`.appnav a[href="${p}"]`); await page.waitForSelector(`.appnav a[href="${p}"][aria-current="page"]`); };

  // ---- 包装仕様表示
  await page.waitForSelector('#lbCoil .lb-row');
  check('左の一覧 35 行', await page.locator('#lbCoil .lb-row').count() === 35);
  check('右の一覧 2 行と、無い№の案内', await page.locator('#lbCoilFilter .lb-row').count() === 2 && (await text('#lb2-missing')).includes('1 件'));
  check('接続中の表示', await until(async () => (await text('#conn')) === '接続中'));
  await page.fill('#txSearch', '9a0007');
  await until(async () => await page.locator('#lbCoil .lb-row').count() < 35);
  const hit = await page.locator('#lbCoil .lb-row').count();
  check('検索で絞る', hit > 0 && hit < 35, hit);
  await page.press('#txSearch', 'Enter');
  await until(async () => (await text('#sel-no')) !== '');
  const no = await text('#sel-no');
  check('Enter で先頭を選び、詳細が出る', /9[aA]0007/.test(no) && (await text('#lbl_v_1')) !== '', no);
  if (mode === 'browser') await page.context().grantPermissions(['clipboard-read', 'clipboard-write']).catch(() => {});
  await page.click('#btn-copy');
  check('コピーの知らせ', await until(async () => (await text('#toast')).includes('コピーしました')), await text('#toast'));
  await page.click('#btn-clear');
  check('検索を消すと全件に戻る', await until(async () => await page.locator('#lbCoil .lb-row').count() === 35));
  await page.click('#lbCoilFilter .lb-row >> nth=1');
  check('右の一覧の選択', await until(async () => (await text('#sel-no')).toLowerCase() === '9a0014'), await text('#sel-no'));

  // ---- マスタ整備
  await go('/maintenance');
  await page.setInputFiles('#file', csv);
  await page.click('#btn-load');
  await page.waitForSelector('#grid tbody tr');
  check('CSV を取り込む', (await text('#page-info')).includes('全 13 行'), await text('#page-info'));
  check('取り込んだだけなら ready', JSON.parse(run('--status').out).state === 'ready');
  await page.click('#btn-delete');
  check('条件削除・重複削除', await until(async () => (await text('#page-info')).includes('全 6 行')), await text('#page-info'));
  check('結果の表示', (await text('#result')).includes('条件による削除: 5 行') && (await text('#result')).includes('重複による削除: 2 行'), await text('#result'));
  check('未保存なら --status は busy', await until(() => JSON.parse(run('--status').out).state === 'busy', 5000));
  let r = run('--stop');
  check('未保存なら --stop は 3', r.code === 3 && r.out.includes('保存していない'), JSON.stringify(r));
  await page.click('#btn-save');
  await until(async () => (await text('#saved')).includes('保存しました'));
  const outDir = path.join(local, 'work', 'output');
  const files = fs.readdirSync(outDir);
  check('保存したファイルが前の版と同じ', files.length === 1 && fs.readFileSync(path.join(outDir, files[0])).toString('base64') === wantSaved, files.join());
  check('保存すると ready に戻る', await until(() => JSON.parse(run('--status').out).state === 'ready', 5000));
  await page.click('#btn-clean');
  check('93列目の整形', await until(async () => (await text('#result')).includes('93列目の変更')), await text('#result'));
  await page.click('#btn-reset');
  check('取込直後に戻す', await until(async () => (await text('#page-info')).includes('全 13 行')));
  // よく使う№(設定の保存)
  await page.fill('#nos', '9a0007\n9a0021');
  await page.click('#btn-nos-check');
  check('№の確認', await until(async () => (await text('#nos-result')).includes('2 件中 2 件')), await text('#nos-result'));
  check('書きかけでも busy', await until(() => JSON.parse(run('--status').out).state === 'busy', 5000));
  await page.click('#btn-nos-save');
  await until(async () => (await text('#nos-result')).includes('保存しました'));
  const saved = JSON.parse(fs.readFileSync(coilFile, 'utf8'));
  check('設定ファイルに保存(ほかの項目はそのまま)', saved.filter_nos === '9a0007,9a0021' && saved.db_folder === coil.db_folder && Object.keys(saved).join() === Object.keys(coil).join(), saved.filter_nos);
  check('変更前の設定の控え', fs.readdirSync(path.join(local, 'backup')).length === 1);
  await page.fill('#db-folder', path.join(tmp, 'data'));
  await page.click('#btn-path-test');
  check('場所の接続確認', await until(async () => /接続できま/.test(await text('#path-result'))), await text('#path-result'));
  await page.click('#btn-path-reset');
  check('元に戻すと ready', await until(() => JSON.parse(run('--status').out).state === 'ready', 5000));
  await go('/');
  check('戻ると右の一覧に反映', await until(async () => (await page.locator('#lbCoilFilter .lb-row').allInnerTexts()).join().includes('9a0021') || (await page.locator('#lbCoilFilter .lb-row').count()) === 2));

  // ---- 状態
  await go('/system');
  check('状態の画面', await until(async () => (await text('#health')).includes(mode === 'browser' ? 'ブラウザ版' : 'デスクトップ版')), await text('#health'));
  check('Python の表示が無い', !(await page.locator('body').innerText()).includes('Python'));
  await page.fill('#log-q', '整備保存');
  await page.click('#btn-log-search');
  check('ログを探す', await until(async () => (await text('#logview')).includes('整備保存')), await text('#logview'));
  if (process.env.SHOT) await page.screenshot({ path: process.env.SHOT });
  check('画面の誤りなし', errors.length === 0, errors.join());

  // ---- 終了
  await page.click('#btn-exit');
  await page.click('.modal-ok');
  const done = await Promise.race([child.exited, sleep(15000).then(() => 'まだ動いている')]);
  check('［終了］で終わる(終了コード 0)', done === 0, done);
  await browser.close().catch(() => {});
  check('終わったあとの --status は 1', run('--status').code === 1);

  // ---- 窓の ×(デスクトップ版)
  if (mode === 'desktop') {
    child = start();
    await until(() => child.lines.find(l => l.event === 'ready'), 60000);
    spawnSync('taskkill', ['/PID', String(child.pid)]); // /F なし = 窓に閉じる合図を送る
    const x = await Promise.race([child.exited, sleep(15000).then(() => 'まだ動いている')]);
    check('窓の × で終わる', x === 0, x);
  }
  const logs = fs.readdirSync(path.join(local, 'logs', 'coilspec')).map(f => fs.readFileSync(path.join(local, 'logs', 'coilspec', f), 'utf8')).join('\n');
  check('ログに納入先の名前が無い', !/サンプル|ｻﾝﾌﾟﾙ|さんぷる/.test(logs));
  console.log(`${n} 項目中 ${bad} 件が不合格`);
  // WebView2 の後始末は exe が終わったあとも少し続く
  try { fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 20, retryDelay: 500 }); } catch (e) {
    const q = win ? spawnSync('powershell', ['-NoProfile', '-Command', "@(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'coil e2e' -and $_.Name -match 'webview2|Coil' }).Count"], { encoding: 'utf8' }).stdout.trim() : '';
    console.log(`作業フォルダが残りました: ${e.code} / 残っているプロセス ${q}`);
  }
  process.exit(bad ? 1 : 0);
})().catch(e => { console.error(e); run('--stop', '--force'); process.exit(1); });
