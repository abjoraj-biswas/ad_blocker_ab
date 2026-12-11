#!/usr/bin/env node
/**
 * test-website.mjs: the website's download logic, with a mocked GitHub API.
 *
 *   PLAYWRIGHT_DIR=<folder with node_modules/playwright> node design/test-website.mjs
 *
 * Serves website/ from a fake origin, answers api.github.com itself (nothing is
 * contacted), and checks Mac, Windows, Linux, phones and iPads; an API failure,
 * no release yet, a release missing a file, odd answers, the sessionStorage cache,
 * and the page without JavaScript. Fails on any console error or CSP violation.
 */
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const SITE = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'website');
const ORIGIN = 'http://snip.test';
const API = 'https://api.github.com/repos/abjoraj-biswas/snip/releases/latest';
const FALLBACK = 'https://github.com/abjoraj-biswas/snip/releases/latest';

async function loadPlaywright() {
  try { return await import('playwright'); } catch {
    const dir = process.env.PLAYWRIGHT_DIR;
    if (!dir) throw new Error('Playwright not found: set PLAYWRIGHT_DIR to a folder with node_modules/playwright');
    return createRequire(path.join(dir, 'x.js'))('playwright');
  }
}
const { chromium } = await loadPlaywright();

let failed = 0;
function check(name, ok, detail) {
  if (!ok) failed++;
  console.log(`${ok ? '✓' : '✗'} ${name}${ok || detail === undefined ? '' : `: ${JSON.stringify(detail)}`}`);
}

const DL = (v, name) => `https://github.com/abjoraj-biswas/snip/releases/download/v${v}/${name}`;
function release(v = '1.5.0', drop = []) {
  const files = [[`Snip-macOS-v${v}.zip`, 41_234_567], [`Snip-Setup-v${v}.exe`, 38_100_000],
    [`Snip-Windows-portable-v${v}.zip`, 40_000_000], [`Snip-Chrome-extension-v${v}.zip`, 812_345], ['SHA256SUMS.txt', 420]];
  return {
    tag_name: `v${v}`, html_url: `https://github.com/abjoraj-biswas/snip/releases/tag/v${v}`,
    assets: files.filter(([n]) => !drop.some((d) => n.startsWith(d))).map(([name, size]) => ({ name, size, browser_download_url: DL(v, name) }))
  };
}

const SYSTEMS = {
  mac: { ua: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36', platform: 'MacIntel', touch: 0 },
  windows: { ua: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36', platform: 'Win32', touch: 0 },
  linux: { ua: 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36', platform: 'Linux x86_64', touch: 0 },
  android: { ua: 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36', platform: 'Linux armv8l', touch: 5 },
  iphone: { ua: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1', platform: 'iPhone', touch: 5 },
  ipad: { ua: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15', platform: 'MacIntel', touch: 5 },
};

const browser = await chromium.launch();

/** Opens the site as `system`, with `api` answering the release request. */
async function open(system, api, { js = true, context = null } = {}) {
  const s = SYSTEMS[system];
  const ctx = context || await browser.newContext({ userAgent: s.ua, javaScriptEnabled: js, viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  const problems = [];
  page.on('console', (m) => { if (m.type() === 'error') problems.push(m.text()); });
  page.on('pageerror', (e) => problems.push(e.message));
  await page.addInitScript(({ platform, touch }) => {
    Object.defineProperty(Navigator.prototype, 'platform', { get: () => platform });
    Object.defineProperty(Navigator.prototype, 'maxTouchPoints', { get: () => touch });
    Object.defineProperty(Navigator.prototype, 'userAgentData', { get: () => undefined });
  }, s);
  let calls = 0;
  await ctx.route('https://api.github.com/**', async (route) => {
    calls++;
    if (route.request().url() !== API) return route.fulfill({ status: 404, body: '{}' });
    const a = typeof api === 'function' ? api() : api;
    if (a === 'abort') return route.abort('internetdisconnected');
    if (typeof a === 'number') return route.fulfill({ status: a, contentType: 'application/json', body: '{"message":"x"}' });
    return route.fulfill({ status: 200, contentType: 'application/json', headers: { 'access-control-allow-origin': '*' }, body: JSON.stringify(a) });
  });
  await ctx.route(`${ORIGIN}/**`, (route) => {
    const p = new URL(route.request().url()).pathname;
    return route.fulfill({ path: path.join(SITE, decodeURIComponent(p.endsWith('/') ? `${p}index.html` : p)) });
  });
  await page.goto(`${ORIGIN}/`);
  await page.waitForLoadState('networkidle');
  await page.waitForTimeout(150);
  const state = await page.evaluate(() => {
    const q = (s) => document.querySelector(s);
    const card = (p) => q(`[data-platform="${p}"]`);
    return {
      hero: q('#hero-download').textContent.trim(), heroHref: q('#hero-download').getAttribute('href'),
      other: q('#hero-other').hidden ? null : q('#hero-other').textContent.trim(),
      version: q('#hero-version').textContent, news: q('#news').textContent, newsLink: q('#news a')?.href || null,
      note: !q('#platform-note').hidden,
      best: [...document.querySelectorAll('.platform-best')].map((c) => c.dataset.platform),
      badges: ['mac', 'win'].map((p) => card(p).querySelector('.badge').textContent),
      primary: [...document.querySelectorAll('.platform .btn-primary')].map((b) => b.closest('[data-platform]').dataset.platform),
      links: Object.fromEntries([...document.querySelectorAll('[data-dl]')].map((a) => [`${a.dataset.dl}${a.closest('.platform') ? '' : '@' + (a.id || a.parentElement.className)}`, a.getAttribute('href')])),
      files: Object.fromEntries([...document.querySelectorAll('[data-file]')].map((e) => [e.dataset.file, e.hidden ? null : e.textContent])),
      notes: q('[data-release]').getAttribute('href'),
    };
  });
  return { page, ctx, state, problems, calls: () => calls };
}
const allFallback = (links) => Object.values(links).every((h) => h === FALLBACK);

// ------------------------------------------------------------------ systems
{
  const { state: s, problems, ctx } = await open('mac', release());
  check('Mac: main button "Download for Mac" → the macOS zip', s.hero === 'Download for Mac' && s.heroHref === DL('1.5.0', 'Snip-macOS-v1.5.0.zip'), s);
  check('Mac: second button "Windows and Chrome"', s.other === 'Windows and Chrome', s.other);
  check('Mac: the Mac card is highlighted and recommended', String(s.best) === 'mac' && String(s.primary) === 'mac' && s.badges[0] === 'Recommended for your Mac', s);
  check('Mac: every file is linked', s.links.mac === DL('1.5.0', 'Snip-macOS-v1.5.0.zip') && s.links.win === DL('1.5.0', 'Snip-Setup-v1.5.0.exe')
    && s.links['win-portable'] === DL('1.5.0', 'Snip-Windows-portable-v1.5.0.zip') && s.links.chrome === DL('1.5.0', 'Snip-Chrome-extension-v1.5.0.zip')
    && Object.entries(s.links).find(([k]) => k.startsWith('sums'))[1] === DL('1.5.0', 'SHA256SUMS.txt'), s.links);
  check('Mac: file names and sizes', s.files.mac === 'Snip-macOS-v1.5.0.zip · 39.3 MB' && s.files.win === 'Snip-Setup-v1.5.0.exe · 36.3 MB'
    && s.files['win-portable'] === ' · 38.1 MB' && s.files.chrome === 'Snip-Chrome-extension-v1.5.0.zip · 793 KB', s.files);
  check('Mac: version 1.5.0, the pill unchanged, release notes linked', s.version === '1.5.0' && s.news === 'New in 1.5: one-click updates'
    && !s.newsLink && s.notes === 'https://github.com/abjoraj-biswas/snip/releases/tag/v1.5.0', s);
  check('Mac: no console errors or CSP violations', problems.length === 0, problems);
  await ctx.close();
}
{
  const { state: s, problems, ctx } = await open('windows', release());
  check('Windows: main button "Download for Windows" → the installer', s.hero === 'Download for Windows' && s.heroHref === DL('1.5.0', 'Snip-Setup-v1.5.0.exe'), s);
  check('Windows: second button "Mac and Chrome"', s.other === 'Mac and Chrome', s.other);
  check('Windows: the Windows card is highlighted and recommended', String(s.best) === 'win' && String(s.primary) === 'win'
    && s.badges[1] === 'Recommended for your PC' && s.badges[0] === 'Apple chip (M1 or newer)', s);
  check('Windows: portable zip as the small link', s.links['win-portable'] === DL('1.5.0', 'Snip-Windows-portable-v1.5.0.zip'), s.links);
  check('Windows: no console errors', problems.length === 0, problems);
  await ctx.close();
}
for (const sys of ['linux', 'android', 'iphone', 'ipad']) {
  const { state: s, problems, ctx } = await open(sys, release());
  check(`${sys}: main button goes to the Download section, with the note`, s.hero === 'Get Snip' && s.heroHref === '#download' && s.note && s.other === null, s);
  check(`${sys}: no card is highlighted; the files are still linked`, s.best.length === 0 && s.primary.length === 0 && s.links.mac.includes('/download/'), s);
  check(`${sys}: no console errors`, problems.length === 0, problems);
  await ctx.close();
}

// ------------------------------------------------------------------ failures
for (const [name, api] of [['offline', 'abort'], ['rate-limited (403)', 403], ['no release yet (404)', 404], ['server error (500)', 500],
  ['not JSON-shaped', { hello: 1 }], ['a beta tag', { ...release(), tag_name: 'v1.6.0-beta.1' }]]) {
  const { state: s, ctx } = await open('mac', api);
  check(`API ${name}: every download falls back to the release page`, allFallback(s.links) && s.heroHref === FALLBACK, s.links);
  check(`API ${name}: version stays 1.5.0, no sizes shown`, s.version === '1.5.0' && Object.values(s.files).every((f) => f === null), s);
  await ctx.close();
}
{
  const { state: s, ctx } = await open('windows', release('1.5.0', ['Snip-Setup']));
  check('Release without the Windows installer: that button falls back, the rest are linked',
    s.links.win === FALLBACK && s.heroHref === FALLBACK && s.files.win === null
    && s.links.mac === DL('1.5.0', 'Snip-macOS-v1.5.0.zip') && s.links['win-portable'] === DL('1.5.0', 'Snip-Windows-portable-v1.5.0.zip'), s);
  await ctx.close();
}
{
  const bad = release();
  bad.assets[0].browser_download_url = 'https://evil.example/Snip-macOS-v1.5.0.zip';
  bad.html_url = 'javascript:alert(1)';
  const { state: s, ctx } = await open('mac', bad);
  check('Links that aren\'t on github.com are ignored', s.links.mac === FALLBACK && s.notes === FALLBACK, s);
  await ctx.close();
}
{
  const { state: s, ctx } = await open('mac', release('1.6.0'));
  check('A newer release (1.6.0): new version, the pill links to its notes', s.version === '1.6.0' && s.news === 'New in 1.6: see what\'s new'
    && s.newsLink === 'https://github.com/abjoraj-biswas/snip/releases/tag/v1.6.0' && s.links.mac === DL('1.6.0', 'Snip-macOS-v1.6.0.zip'), s);
  await ctx.close();
}

// ------------------------------------------------------------------ cache
{
  const ctx = await browser.newContext({ userAgent: SYSTEMS.mac.ua });
  const first = await open('mac', release(), { context: ctx });
  await first.page.reload(); await first.page.waitForLoadState('networkidle');
  check('The release is asked for once per hour (sessionStorage)', first.calls() === 1, first.calls());
  await first.page.evaluate(() => { const c = JSON.parse(sessionStorage.getItem('snip-release')); c.at -= 61 * 60 * 1000; sessionStorage.setItem('snip-release', JSON.stringify(c)); });
  await first.page.reload(); await first.page.waitForLoadState('networkidle');
  check('…and again after an hour', first.calls() === 2, first.calls());
  await ctx.close();
}
{
  const ctx = await browser.newContext({ userAgent: SYSTEMS.mac.ua });
  const r = await open('mac', 500, { context: ctx });
  await r.page.reload(); await r.page.waitForLoadState('networkidle');
  check('A failed request isn\'t cached', r.calls() === 2, r.calls());
  await ctx.close();
}

// ------------------------------------------------------------------ no JavaScript
{
  const { state: s, ctx, calls } = await open('windows', release(), { js: false });
  check('Without JavaScript: the design\'s defaults, every download goes to the release page',
    s.hero === 'Download for Mac' && allFallback(s.links) && String(s.best) === 'mac' && s.version === '1.5.0' && calls() === 0, s);
  await ctx.close();
}

await browser.close();
console.log(failed ? `\n${failed} failed` : '\nall passed');
process.exit(failed ? 1 : 0);
