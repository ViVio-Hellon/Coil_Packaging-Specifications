// 前の版(枝 before-rust)で使っていた端末に、exe をそのまま重ねて置いたときの引き継ぎを確かめる。
//   node e2e/takeover.js <exe> <前の版のフォルダ> <前の版を動かすコマンド>
// 前の版の置き場所・設定・ログ・出力を、消さず・作り直さず・同じ内容で使えること。データはすべて架空。
'use strict';
const fs = require('fs'), os = require('os'), path = require('path'), http = require('http');
const { spawn, spawnSync } = require('child_process');
const [, , exeArg, oldArg, py] = process.argv;
const win = process.platform === 'win32';
const repo = path.join(__dirname, '..');
const tmp = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'coil takeover ')));
const app = path.join(tmp, 'アプリ (試験)'), data = path.join(tmp, 'data');
const appData = path.join(tmp, 'local'), local = win ? path.join(appData, 'CoilPackagingSpec') : appData;
fs.mkdirSync(data);
fs.cpSync(oldArg, app, { recursive: true, filter: f => !/[\\/](\.git|tests|docs|tools)$/.test(f) });
const env = Object.assign({}, process.env, win ? { LOCALAPPDATA: appData } : { APP_LOCAL_BASE: appData }, { COIL_QUIET: '1', PYTHONUTF8: '1' });
delete env.LAUNCHER_CONTRACT_TEST_BUSY;
const file = (...p) => path.join(app, ...p);
const json = f => JSON.parse(fs.readFileSync(f, 'utf8').replace(/^\ufeff/, ''));

// 見本の表から SQLite を作る
const dbFile = path.join(data, '見本.sqlite3');
fs.writeFileSync(path.join(tmp, 'make.py'), `
import sys, sqlite3
sys.path.insert(0, sys.argv[1])
import logging
from app.repositories.access_repository import DumpFileReader
from pathlib import Path
t = DumpFileReader(Path(sys.argv[2]), logging.getLogger("x")).read_table("", "T")
c = sqlite3.connect(sys.argv[3])
c.execute("CREATE TABLE [コイル包装仕様マスタ] (%s)" % ",".join("[%s]" % n for n in t.field_names))
c.executemany("INSERT INTO [コイル包装仕様マスタ] VALUES (%s)" % ",".join("?" * len(t.field_names)), t.rows)
c.commit()
`);
const made = spawnSync(py, ['-B', path.join(tmp, 'make.py'), app, path.join(repo, 'core/tests/golden/sample.tsv'), dbFile], { encoding: 'utf8', env });
if (made.status !== 0) { console.error(made.stderr); process.exit(1); }
const coilFile = file('config', 'coilmaster.json');
const coil = json(coilFile);
Object.assign(coil, { data_source: 'sqlite', db_folder: data + path.sep, db_file: '見本.sqlite3', filter_nos: '9a0007,9a0014', target_url: 'http://example.invalid/' });
fs.writeFileSync(coilFile, JSON.stringify(coil, null, 2) + '\n');

let n = 0, bad = 0;
const check = (name, ok, detail) => { n++; if (!ok) bad++; console.log((ok ? '[OK] ' : '[NG] ') + name + (ok || detail === undefined ? '' : ' : ' + detail)); };
const sleep = ms => new Promise(r => setTimeout(r, ms));
async function until(f, ms = 60000) { const end = Date.now() + ms; for (;;) { try { const v = await f(); if (v) return v; } catch (e) { /* まだ */ } if (Date.now() > end) return false; await sleep(200); } }
const alive = pid => { try { process.kill(pid, 0); return true; } catch (e) { return false; } };
function call(base, method, p, body) {
  return new Promise((ok, ng) => {
    const u = new URL(p, base), raw = body === undefined ? '' : JSON.stringify(body);
    const r = http.request(u, { method, headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(raw), Origin: u.origin } }, res => {
      let t = ''; res.setEncoding('utf8'); res.on('data', d => t += d);
      res.on('end', () => { try { ok(JSON.parse(t)); } catch (e) { ok(t); } });
    });
    r.on('error', ng); r.end(raw);
  });
}
const exe = file(path.basename(exeArg));
const run = (...a) => { const r = spawnSync(exe, a, { env, encoding: 'utf8', timeout: 90000 }); return { code: r.status, out: (r.stdout || '').trim() }; };
const tree = dir => fs.readdirSync(dir, { recursive: true, withFileTypes: true }).filter(e => e.isFile()).map(e => path.join(e.parentPath || e.path, e.name));

// 画面に出る答えを両方の版から取る(毎回変わる番号と時刻は除く)
async function answers(base) {
  const f = await call(base, 'POST', '/api/coilmaster/open', {});
  const out = { lb1: f.lb1, lb2: f.lb2, detail: [], search: [] };
  for (let i = 0; i < f.lb1.length; i++) out.detail.push((await call(base, 'POST', `/api/coilmaster/${f.form_id}/select`, { lb: '1', index: i })).captions);
  for (const k of ['sample', 'サンプル', 'ｶ', '9a', '見本']) out.search.push((await call(base, 'POST', `/api/coilmaster/${f.form_id}/filter`, { keyword: k })).lb1);
  await call(base, 'POST', `/api/coilmaster/${f.form_id}/close`, {});
  const p = await call(base, 'GET', '/api/maintenance/db-path');
  out.path = [p.db_folder, p.db_file, p.db_path];
  out.nos = (await call(base, 'GET', '/api/maintenance/filter-nos')).nos;
  out.output = (await call(base, 'GET', '/api/maintenance/settings')).output_dir;
  return out;
}

(async () => {
  // ---- 前の版でふつうに使う
  const start = spawnSync(py, [file('start_app.py'), '--no-browser'], { env, cwd: app, encoding: 'utf8', timeout: 120000, stdio: ['ignore', 'ignore', 'ignore'] });
  const info = await until(() => json(path.join(local, 'runtime', 'instance.json')), 30000);
  check('前の版が動く', start.status === 0 && info && info.url, start.status);
  if (!info) process.exit(1);
  const raw = Buffer.from('\ufeff見出し,b,c\r\n1,2,3\r\n', 'utf8').toString('base64');
  const sheet = (await call(info.url, 'POST', '/api/maintenance/load?name=' + encodeURIComponent('見本.csv'), { name: '見本.csv', data_b64: raw })).info;
  const saved = await call(info.url, 'POST', `/api/maintenance/${sheet.sheet_id}/save`, {});
  const nos = await call(info.url, 'POST', '/api/maintenance/filter-nos', { text: '9a0021 9a0007', before: { filter_nos: '9a0007,9a0014' } });
  check('前の版で保存した', saved.ok !== false && fs.existsSync(saved.path) && nos.ok, JSON.stringify([saved, nos]));
  const before = await answers(info.url);
  check('前の版で一覧が出る', before.lb1.length === 35 && before.lb2.length === 2, `${before.lb1.length} / ${before.lb2.length}`);

  // ---- 前の版が動いたまま、exe を同じフォルダに置いて使う
  fs.copyFileSync(exeArg, exe);
  fs.chmodSync(exe, 0o755);
  let r = run('--launcher-protocol', '1');
  check('前の版が動いている間は二重に開かない', r.code !== 0 && r.out.includes('already_running_other_mode'), JSON.stringify(r));
  check('前の版は動いたまま', alive(info.pid));
  r = run('--status');
  const st = r.out ? JSON.parse(r.out) : {};
  check('--status が前の版を見つける', r.code !== 1 && st.pid === info.pid, JSON.stringify(r));
  const keep = tree(local).filter(f => !/[\\/](runtime|pycache|cache)[\\/]/.test(f)).map(f => [f, fs.readFileSync(f)]);
  r = run('--stop');
  check('--stop で前の版を終える', r.code === 0 && await until(() => !alive(info.pid), 15000), JSON.stringify(r));

  // ---- exe に替える(前の版のファイルは取り除く)
  for (const f of ['app', 'app_core', 'server.py', 'start_app.py', 'launch_guard.py', 'process_manager.py', 'requirements.txt', 'loading.html']) fs.rmSync(file(f), { recursive: true, force: true });
  const child = spawn(exe, ['--browser', '--launcher-protocol', '1'], { env, cwd: tmp });
  let text = '';
  child.stdout.on('data', d => text += d);
  child.stderr.on('data', d => process.stderr.write(d));
  const ready = await until(() => text.split('\n').filter(Boolean).map(l => JSON.parse(l)).find(l => l.event === 'ready'));
  check('exe が起動する', !!ready, text);
  if (!ready) process.exit(1);
  const base = new URL('/', ready.url).href;
  const after = await answers(base);
  for (const [k, name] of [['lb1', '左の一覧の並び'], ['lb2', '右の一覧'], ['detail', '全件の詳細'], ['search', '検索の結果'], ['path', 'データベースの場所'], ['nos', '前の版で保存した№'], ['output', '整備の保存先']])
    check(name + 'が同じ', JSON.stringify(before[k]) === JSON.stringify(after[k]), k === 'output' || k === 'path' ? JSON.stringify([before[k], after[k]]) : undefined);
  const again = await call(base, 'POST', '/api/maintenance/load', { name: '見本.csv', data_b64: raw });
  const saved2 = await call(base, 'POST', `/api/maintenance/${again.info.sheet_id}/save`, {});
  check('整備の保存: 同じフォルダに、同じ中身', path.dirname(saved2.path) === path.dirname(saved.path) && saved2.path !== saved.path && fs.readFileSync(saved2.path).equals(fs.readFileSync(saved.path)), JSON.stringify(saved2));
  check('前の版のログを探せる', (await call(base, 'GET', '/api/system/logs/search?q=Python%3D')).hits.length > 0);
  r = run('--stop');
  check('exe が終わる', r.code === 0 && await until(() => child.exitCode !== null, 15000), JSON.stringify(r));
  const lost = keep.filter(([f, b]) => !fs.existsSync(f) || !fs.readFileSync(f).subarray(0, b.length).equals(b)).map(x => x[0]);
  check(`前の版のファイル ${keep.length} 個が残る(ログは追記だけ)`, keep.length > 3 && lost.length === 0, lost.join());
  console.log(`${n} 項目中 ${bad} 件が不合格`);
  fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 5 });
  process.exit(bad ? 1 : 0);
})().catch(e => { console.error(e); run('--stop', '--force'); process.exit(1); });
