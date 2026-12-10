#!/usr/bin/env node
/**
 * End-to-end test of updates and of moving to the permanent folder:
 *
 *   npx -y -p playwright node scripts/test-update.mjs
 *   (PYTHON=… for another Python; macOS and Linux)
 *
 * The real extension in Chromium talks to the real bridge of the desktop app
 * (desktop-shared/native_host.py) and to a fake GitHub on this computer. All
 * data is in a temp folder; your own Snip is never touched. After every step
 * chrome.storage and the app's totals must be exactly what they were.
 */
import { execFileSync, spawn } from 'node:child_process';
import { chmodSync, cpSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';

const EXT = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const SHARED = path.join(EXT, '..', 'desktop-shared');
const PYTHON = execFileSync(process.env.PYTHON || 'python3', ['-c', 'import sys; print(sys.executable)'], { encoding: 'utf8' }).trim();
const ID = 'jejkcfepcpnlbioppnkpbcbdplpndlef';
const NEW = '9.9.0';
const manifestOf = (dir) => JSON.parse(readFileSync(path.join(dir, 'manifest.json'), 'utf8'));
const VERSION = manifestOf(EXT).version;

async function loadPlaywright() {
  try {
    return await import('playwright');
  } catch {
    const dir = process.env.PLAYWRIGHT_DIR;
    if (!dir) throw new Error('Playwright not found: run with npx -p playwright, or set PLAYWRIGHT_DIR');
    return createRequire(path.join(dir, 'x.js'))('playwright');
  }
}

let failed = 0;
function check(name, ok, detail = '') {
  if (!ok) failed++;
  console.log(`${ok ? '✓' : '✗'} ${name}${ok || detail === '' ? '' : `: ${JSON.stringify(detail)}`}`);
}
const sleep = (ms) => new Promise((r) => { setTimeout(r, ms); });
async function until(what, test, seconds = 20) {
  let last;
  let why = '';
  for (const end = Date.now() + seconds * 1000; Date.now() < end; await sleep(150)) {
    last = await Promise.resolve().then(test).catch((err) => { why = err.message; });
    if (last) return last;
  }
  throw new Error(`Timed out: ${what} (${why || JSON.stringify(last)})`);
}
/** The same for any order of keys. */
const sorted = (v) => (Array.isArray(v) ? v.map(sorted) : v && typeof v === 'object'
  ? Object.fromEntries(Object.keys(v).sort().map((k) => [k, sorted(v[k])])) : v);
const same = (a, b) => JSON.stringify(sorted(a)) === JSON.stringify(sorted(b));

const { chromium } = await loadPlaywright(); // before anything is started
const tmp = realpathSync(mkdtempSync(path.join(tmpdir(), 'snip-update-')));
const at = (...p) => path.join(tmp, ...p);
const copyExtension = (to) => cpSync(EXT, to, { recursive: true,
  filter: (f) => !['scripts', '_metadata', 'node_modules', 'package.json', '.DS_Store'].includes(path.relative(EXT, f).split(path.sep)[0]) });

// The app's code, with the extension it brings along. A copy, because macOS
// doesn't let programs started by Chromium read the Desktop or Documents folder.
const TESTS = at('src', 'desktop-shared', 'tests');
cpSync(SHARED, at('src', 'desktop-shared'), { recursive: true,
  filter: (f) => !['__pycache__', '.pytest_cache', 'assets'].includes(path.basename(f)) });
copyExtension(at('src', 'chrome-extension'));

// ---- the world: a git project, a published 9.9.0, a fake GitHub
copyExtension(at('project'));
mkdirSync(at('project', '.git'));
copyExtension(at('next'));
writeFileSync(at('next', 'manifest.json'), JSON.stringify({ ...manifestOf(EXT), version: NEW }, null, 2));
writeFileSync(at('next', 'new-in-9.txt'), 'new');
mkdirSync(at('assets'));
execFileSync(PYTHON, ['-c', 'import shutil,sys; shutil.make_archive(sys.argv[1], "zip", sys.argv[2])',
  at('assets', `Snip-Chrome-extension-v${NEW}`), at('next')]);
execFileSync('openssl', ['req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2', '-subj', '/CN=api.github.com',
  '-keyout', at('key.pem'), '-out', at('cert.pem')], { stdio: 'ignore' });
const github = spawn(PYTHON, [path.join(TESTS, 'fake_github.py'), '--assets', at('assets'), '--version', NEW,
  '--cert', at('cert.pem'), '--key', at('key.pem')], { stdio: ['pipe', 'pipe', 'ignore'] });
process.on('exit', () => github.kill());
const lines = createInterface({ input: github.stdout })[Symbol.asyncIterator]();
const readLine = async () => JSON.parse((await lines.next()).value);
const { base, https } = await readLine();
const tell = (command) => { github.stdin.write(`${command}\n`); return readLine(); };

// ---- the desktop app's bridge
const installApp = () => {
  writeFileSync(at('host.sh'), `#!/bin/sh\nexec "${PYTHON}" "${path.join(TESTS, 'sandbox_host.py')}" "${at('app')}" "${base}" "$@"\n`);
  chmodSync(at('host.sh'), 0o755);
  mkdirSync(at('profile', 'NativeMessagingHosts'), { recursive: true });
  writeFileSync(at('profile', 'NativeMessagingHosts', 'com.snip.stats.json'), JSON.stringify({ name: 'com.snip.stats',
    description: 'test', path: at('host.sh'), type: 'stdio', allowed_origins: [`chrome-extension://${ID}/`] }));
};
const dataDir = () => path.join(at('app'), readdirSync(at('app')).find((n) => /snip/i.test(n)));
const permanent = () => path.join(dataDir(), 'extension');
const backups = () => readdirSync(path.join(dataDir(), 'extension-backups')).filter((n) => /^storage-/.test(n))
  .map((n) => JSON.parse(readFileSync(path.join(dataDir(), 'extension-backups', n), 'utf8')));
const appTotal = () => Number(execFileSync(PYTHON, ['-c',
  'import sqlite3,sys; print(sqlite3.connect(sys.argv[1]).execute("SELECT SUM(total_blocked) FROM lifetime").fetchone()[0])',
  path.join(dataDir(), 'stats.db')], { encoding: 'utf8' }));

const ctx = await chromium.launchPersistentContext(at('profile'), {
  channel: 'chromium', headless: true, ignoreDefaultArgs: ['--disable-extensions'],
  args: ['--enable-unsafe-extension-debugging', '--ignore-certificate-errors',
    `--host-resolver-rules=MAP api.github.com:443 127.0.0.1:${https}, MAP * ~NOTFOUND, EXCLUDE 127.0.0.1`]
});
try {
  const cdp = await ctx.browser().newBrowserCDPSession();
  const load = (dir) => cdp.send('Extensions.loadUnpacked', { path: dir }); // what "Load unpacked" does
  const worker = (fn, arg) => until('the background worker', async () => {
    const w = ctx.serviceWorkers().filter((x) => x.url().includes(ID)).at(-1);
    return w && { v: await Promise.race([w.evaluate(fn, arg), sleep(4000).then(() => { throw new Error('gone'); })]) };
  }).then((r) => r.v);
  const all = () => worker(() => chrome.storage.local.get(null));
  const url = (p) => `chrome-extension://${ID}/${p}`;
  let page;
  const openAbout = async () => {
    await page?.close().catch(() => {});
    page = await ctx.newPage();
    await until('the About tab', async () => {
      await page.goto(url('options/options.html#about'));
      await page.waitForFunction(() => document.getElementById('versionText').textContent !== 'Snip', null, { timeout: 2000 });
      return true;
    });
  };
  const send = (type, payload = {}) => page.evaluate(async (m) => {
    const r = await chrome.runtime.sendMessage(m);
    if (!r.ok) throw new Error(r.error);
    return r.result;
  }, { type, ...payload });
  const state = () => send('getUpdateState');
  /** Waits for a message that matches (the last one may still be there). */
  const problemIs = (re) => until(`a message like ${re}`, async () => {
    const t = await page.innerText('#updateProblem');
    if (!re.test(t)) throw new Error(t || 'no message');
    return true;
  });
  const problem = async () => {
    await page.waitForSelector('#updateProblem:not([hidden])', { timeout: 20000 });
    return page.innerText('#updateProblem');
  };
  /** What the user would miss. */
  const KEYS = ['enabled', 'allowlist', 'allowlistDates', 'customBlock', 'customBlockDates', 'totalBlocked', 'youtubeBlocked',
    'history', 'firstUse', 'autoUpdateCheck'];
  const mine = async () => {
    const s = await all();
    return Object.fromEntries(KEYS.map((k) => [k, s[k]]));
  };
  const rules = () => worker(async () => (await chrome.declarativeNetRequest.getDynamicRules())
    .map((r) => `${r.action.type} ${r.condition.requestDomains[0]}`).sort());

  // Chrome only runs unpacked extensions in developer mode.
  const extensions = await ctx.newPage();
  await extensions.goto('chrome://extensions');
  await extensions.evaluate(() => chrome.developerPrivate.updateProfileConfiguration({ inDeveloperMode: true }));
  await extensions.close();

  // ---- 1. An existing user of 1.4.0 gets this version (loaded from the project folder, no app)
  check('the ID comes from the key', (await load(at('project'))).id === ID);
  const today = await worker(() => { const d = new Date(); return [d.getFullYear(), d.getMonth() + 1, d.getDate()].map((n) => String(n).padStart(2, '0')).join('-'); });
  const DATA = {
    enabled: true, allowlist: ['bank.example', 'github.com'], customBlock: ['ads.example.net'],
    allowlistDates: { 'bank.example': '2026-11-14T12:00:00.000Z', 'github.com': '2026-11-28T12:00:00.000Z' },
    customBlockDates: { 'ads.example.net': '2026-12-01T12:00:00.000Z' },
    totalBlocked: 18342, youtubeBlocked: 145, firstUse: '2026-10-09T12:00:00.000Z', statsVersion: 1,
    history: { [today]: { total: 1204, youtube: 45 }, '2026-12-01': { total: 900, youtube: 100 } }
  };
  const queue = [{ id: 'sent-before-0001', hour: `${today} 00`, domains: { 'a.example': 5 } }, { id: null, hour: `${today} 00`, domains: { 'b.example': 7 } }];
  await sleep(500);
  await worker(async (d) => { await chrome.storage.local.clear(); await chrome.storage.local.set(d); }, { ...DATA, desktopQueue: queue });
  await load(at('project')); // reload
  await until('a start', async () => (await all()).installId);
  let s = await all();
  check('upgrading from 1.4.0: the data is as it was', same(Object.fromEntries(Object.keys(DATA).map((k) => [k, s[k]])), DATA)
    && !s.newCopy, s);
  const before = await mine();

  // ---- 2. Checking
  await openAbout();
  await until('the automatic check', async () => (await state()).available === NEW);
  check('automatic check finds the new version', true);
  const asked = (await tell('requests')).length;
  await page.click('#checkBtn');
  await until('an answer', async () => (await tell('requests')).length > asked && !(await state()).checking);
  const requests = await tell('requests');
  check('asks again with the ETag, and only /releases/latest', /^W\//.test(requests.at(-1)[1])
    && requests.every(([p]) => p === '/repos/abjoraj-biswas/snip/releases/latest'), requests);
  check('release notes are plain text', /• Faster updates/.test(await page.innerText('#notesText'))
    && await page.locator('#notesText *').count() === 0, await page.innerText('#notesText'));
  await load(at('project'));
  await until('a start', async () => (await all()).installId);
  await sleep(1000);
  check('a restart doesn\'t ask again on the same day', (await tell('requests')).length === requests.length);
  await openAbout();
  check('banner on the options page', await page.innerText('#updateBannerText') === `Snip ${NEW} is available`);
  const title = () => worker(() => chrome.action.getTitle({}));
  check('dot on the icon', await title() === `Snip ${NEW} is available`);
  const popup = await ctx.newPage();
  await popup.goto(url('popup/popup.html'));
  check('banner in the popup', await until('the popup', () => popup.innerText('#updateText')) === `Snip ${NEW} is available`);
  await popup.close();
  await tell('fail 429');
  await page.click('#checkBtn');
  await page.waitForSelector('#toast.error.show');
  check('rate limit: says how long to wait, keeps what it knew', /about 2 min/.test(await page.innerText('#toast'))
    && (await state()).available === NEW, await page.innerText('#toast'));
  await tell('fail 0');
  await page.click('#bannerLater');
  await page.waitForSelector('#updateBanner', { state: 'hidden' });
  check('Later hides the banner and the dot, not the button', await title() === 'Snip' && await page.isVisible('#updateNow'));

  // ---- 3. Without the app
  const opened = ctx.waitForEvent('page');
  await page.click('#updateNow');
  check('no app: opens the release page', (await (await opened).evaluate(() => location.href).catch(() => ''),
    await until('the tab', () => worker(async (v) => (await chrome.tabs.query({})).some((t) => (t.pendingUrl || t.url).endsWith(`/snip/releases/tag/v${v}`)), NEW))));
  check('no app: shows the steps', /by hand/.test(await problem()) && await page.isVisible('#manualCard')
    && await page.innerText('#zipName') === `Snip-Chrome-extension-v${NEW}.zip`);
  await page.click('#moveBtn');
  await page.waitForSelector('#moveNoApp:not([hidden])');
  const [download] = await Promise.all([page.waitForEvent('download'), page.click('#moveFile')]);
  const file = JSON.parse(readFileSync(await download.path(), 'utf8'));
  check('no app: the data as a file', /^snip-data-.*\.json$/.test(download.suggestedFilename())
    && file.storage.totalBlocked === 18342 && file.storage.desktopQueue.every((b) => b.id), file);
  check('nothing changed', same(await mine(), before));

  // ---- 4. With the app, but loaded from a git project
  installApp();
  await page.click('#updateNow');
  await problemIs(/permanent folder/);
  check('the project folder is never updated', manifestOf(at('project')).version === VERSION && !existsSync(at('project', 'new-in-9.txt')));

  // ---- 5. Moving to the permanent folder
  await page.click('#moveBtn');
  await page.waitForSelector('#moveSteps:not([hidden])', { timeout: 20000 });
  check('move: the app prepared the folder', await page.innerText('#movePath') === permanent()
    && manifestOf(permanent()).version === VERSION && readFileSync(path.join(dataDir(), 'opened.txt'), 'utf8') === permanent());
  check('move: the data is saved first', backups().length === 1 && !backups()[0].claimed && backups()[0].content.storage.totalBlocked === 18342);
  check('move: same ID', (await load(permanent())).id === ID);
  const again = await until('the About tab again', () => ctx.pages().find((p) => p !== page && p.url() === url('options/options.html#about')));
  await openAbout();
  await again.close();
  await until('the data check', async () => /permanent folder/.test((await state()).note));
  await openAbout();
  check('move: chrome.storage is identical', same(await mine(), before), await mine());
  check('move: says so, and the steps are gone', /statistics were kept/.test(await page.innerText('#updateNoteText'))
    && !(await page.isVisible('#moveCard')), await page.innerText('#panel-about'));
  check('move: the backup is done', backups().every((b) => b.claimed));
  await until('the waiting counts', () => appTotal() === 12);
  check('the app counted the waiting batches once', appTotal() === 12);

  // ---- 6. Updates that must not happen
  await tell('sums wrong');
  await page.click('#updateNow');
  check('wrong checksum: refused', /checksum/.test(await problem()), await problem());
  check('wrong checksum: files and data untouched', manifestOf(permanent()).version === VERSION
    && !existsSync(path.join(permanent(), 'new-in-9.txt')) && same(await mine(), before) && !(await all()).pendingCheck);
  await tell('sums good');
  mkdirSync(path.join(permanent(), '.git'));
  await page.click('#updateNow');
  await problemIs(/git project/);
  check('a git folder is refused, even in the permanent place', manifestOf(permanent()).version === VERSION);
  rmSync(path.join(permanent(), '.git'), { recursive: true });

  // ---- 7. The update
  const { installId } = await all();
  await page.click('#updateNow');
  await until('the new version', () => worker((v) => chrome.runtime.getManifest().version === v, NEW), 40);
  const about = await until('the About tab again', () => ctx.pages().find((p) => p.url() === url('options/options.html#about')));
  await openAbout();
  if (about !== page) await about.close().catch(() => {});
  await until('the data check', async () => (await state()).note);
  await openAbout();
  check('updated, and the About tab is back', (await state()).version === NEW
    && await page.innerText('#updateNoteText') === `Updated to ${NEW}. Your lists, settings and statistics were kept.`, await state());
  check('chrome.storage is identical', same(await mine(), before) && (await all()).installId === installId, await mine());
  check('blocking rules are the same', same(await rules(), ['allowAllRequests bank.example', 'allowAllRequests github.com', 'block ads.example.net']), await rules());
  check('the app\'s total is the same', appTotal() === 12, appTotal());
  check('no banner, no dot', !(await page.isVisible('#updateBanner')) && await title() === 'Snip');
  check('old files are backed up', readdirSync(path.join(dataDir(), 'extension-backups')).some((n) => n.startsWith(`files-${VERSION}-`)));
  check('the new files are there', existsSync(path.join(permanent(), 'new-in-9.txt')));

  // ---- 8. Data that disappears comes back
  await send('prepareMove');
  await worker(async () => {
    await chrome.storage.local.remove(['allowlist', 'allowlistDates', 'history', 'totalBlocked', 'firstUse']);
    chrome.runtime.reload();
  }).catch(() => {});
  await until('the data check', async () => { const x = await all(); return !x.pendingCheck && x.updateNote; });
  check('lost data is put back', same(await mine(), before) && /put back/.test((await all()).updateNote), await all());
  check('…with its rules', (await rules()).length === 3, await rules());

  // ---- 9. Removed from Chrome first, against the advice
  await openAbout();
  await send('prepareMove');
  await cdp.send('Extensions.uninstall', { id: ID });
  await sleep(500);
  await load(permanent());
  await until('the data', async () => (await all()).totalBlocked === 18342);
  s = await all();
  check('a new copy takes over the saved data', same(await mine(), before) && s.installId !== installId && !s.newCopy, s);
  await openAbout();
  await page.click('#tab-backup');
  for (let i = 0; i < 2; i++) { // the file from step 3, twice
    const [chooser] = await Promise.all([page.waitForEvent('filechooser'), page.click('#importBtn')]);
    await chooser.setFiles({ name: 'snip-data.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(file)) });
    await page.waitForFunction(() => /were added/.test(document.getElementById('toast').textContent));
    await page.evaluate(() => { document.getElementById('toast').textContent = ''; });
  }
  check('loading the data file as well counts nothing twice', same(await mine(), before), await mine());
  await send('resetStats');
  await worker(() => chrome.runtime.reload()).catch(() => {});
  await sleep(2500);
  check('a reset stays a reset', (await all()).totalBlocked === 0 && (await mine()).allowlist.length === 2);
  await sleep(500);
  check('the app\'s total is still the same', appTotal() === 12, appTotal());
} catch (err) {
  check('finished', false, err.stack);
} finally {
  await ctx.close();
  rmSync(tmp, { recursive: true, force: true });
}
console.log(failed ? `\n✗ ${failed} check(s) failed` : '\n✓ all checks passed');
process.exit(failed ? 1 : 0);
