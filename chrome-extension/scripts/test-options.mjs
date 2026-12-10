#!/usr/bin/env node
/**
 * Test of the options page (options/) and the data behind it (background.js).
 *
 *   npx -y -p playwright node scripts/test-options.mjs
 *   (needs Playwright's Chromium: npx playwright install chromium)
 *
 * 1. Screenshots of every tab, light and dark, with a mocked chrome API, into
 *    ../screenshots/options-v2/ (or SHOTS_DIR), the chart in all its states
 *    into stats/ and the popup into popup/. Also checks that long numbers fit.
 * 2. Behaviour, with the real extension loaded in Chromium (temporary
 *    profile): lists and dates, power button, counters, reset, export, import
 *    (also old files), tabs, keyboard. No website is contacted.
 */
import { mkdirSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { addDays } from '../lib/stats.js';

const EXT = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const SHOTS = path.resolve(process.env.SHOTS_DIR || path.join(EXT, '..', 'screenshots', 'options-v2'));

async function loadPlaywright() {
  try {
    return await import('playwright');
  } catch {
    const dir = process.env.PLAYWRIGHT_DIR; // folder containing node_modules/playwright
    if (!dir) throw new Error('Playwright not found: run with npx -p playwright, or set PLAYWRIGHT_DIR');
    return createRequire(path.join(dir, 'x.js'))('playwright');
  }
}

let failed = 0;
function check(name, ok, detail = '') {
  if (!ok) failed++;
  console.log(`${ok ? '✓' : '✗'} ${name}${ok || detail === '' ? '' : `: ${JSON.stringify(detail)}`}`);
}
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const problems = []; // console errors and exceptions, from every page
function watch(page) {
  page.on('pageerror', (e) => problems.push(e.message));
  page.on('console', (m) => { if (['error', 'warning'].includes(m.type())) problems.push(m.text()); });
}

const { chromium } = await loadPlaywright();

// ---------------------------------------------------------------- 1. screenshots
const FULL = {
  enabled: true,
  allowlist: ['bank.example.in', 'github.com', 'youtube.com'],
  customBlock: ['ads.example.net', 'metrics.shop.com'],
  allowlistDates: {
    'youtube.com': '2026-12-02T12:00:00Z', 'github.com': '2026-11-28T12:00:00Z', 'bank.example.in': '2026-11-14T12:00:00Z'
  },
  customBlockDates: { 'ads.example.net': '2026-12-03T12:00:00Z', 'metrics.shop.com': '2026-12-01T12:00:00Z' },
  totalBlocked: 18342, youtubeBlocked: 145, blockedToday: 1204, pageBlocked: 47, pageHost: 'news.example.com', firstUse: '2026-12-09T12:00:00Z'
};
const EMPTY = {
  ...FULL, enabled: false, allowlist: [], customBlock: [], allowlistDates: {}, customBlockDates: {},
  totalBlocked: 0, youtubeBlocked: 0, blockedToday: 0, pageBlocked: null, pageHost: null
};
const TABS = ['allowlist', 'custom', 'stats', 'backup', 'about'];
const ABOUT = {
  version: '1.5.0', auto: true, checking: false, checkedAt: Date.parse('2026-12-09T11:55:00Z'), available: '1.6.0', offered: '1.6.0',
  release: { version: '1.6.0', notes: `Faster updates\n\n${'• Something that is new in this version of Snip, in one or two lines\n'.repeat(14)}` },
  page: 'https://github.com/abjoraj-biswas/snip/releases/tag/v1.6.0', installed: true, note: '', running: null, problem: null
};
// The About tab in other situations: [name, changes]
const ABOUT_STATES = [
  ['newest', { available: null, offered: null, note: 'Updated to 1.5.0. Your lists, settings and statistics were kept.' }],
  ['updating', { running: { step: 'Downloading Snip 1.6.0…', progress: 0.4 } }],
  ['move', { installed: false, available: null, offered: null, release: null }],
  ['manual', { installed: false, problem: { manual: true,
    text: 'The Snip app isn\'t installed on this computer, or can\'t be started. So this update has to be done by hand: the steps are below.' } }]
];

/** `count` days of made-up history up to 9 Dec 2026, the same every time. */
function demoHistory(count) {
  const history = {};
  for (let i = 0; i < count; i++) {
    const total = i === 0 ? 1204 : Math.round(900 + 700 * Math.sin(i * 1.7) + 500 * Math.sin(i / 9) ** 2);
    if (total > 0) history[addDays('2026-12-09', -i)] = { total, youtube: i === 0 ? 145 : Math.round(total * (0.1 + 0.08 * Math.sin(i))) };
  }
  return history;
}
/** Bad text anywhere on the page, also in hidden parts and attributes. */
const badText = (page) => page.evaluate(() =>
  document.documentElement.outerHTML.match(/.{0,40}(NaN|Invalid Date|undefined|\bnull\b|Infinity).{0,20}/)?.[0] || '');

/** Opens the options page with a mocked chrome API (served from a fake website). */
async function mockPage(browser, { state, history, width = 1100, height = 720, scheme = 'light', motion = 'reduce', oldWorker = false, about = {} }) {
  const page = await browser.newPage({
    viewport: { width, height }, colorScheme: scheme, deviceScaleFactor: 2, reducedMotion: motion, locale: 'en-US'
  });
  watch(page);
  await page.route('http://snip.test/**', (route) =>
    route.fulfill({ path: path.join(EXT, decodeURIComponent(new URL(route.request().url()).pathname)) }));
  await page.clock.setFixedTime(new Date('2026-12-09T12:00:00Z'));
  await page.addInitScript(([s, h, old, a]) => {
    window.chrome = { runtime: { sendMessage: async ({ type }) => {
      if (type === 'getUpdateState') return old ? undefined : { ok: true, result: a };
      if (type === 'prepareMove') return { ok: true, result: { path: '/Users/someone/Library/Application Support/Snip/extension' } };
      if (type !== 'getHistory') return { ok: true, result: s };
      return old ? undefined : { ok: true, result: { today: '2026-12-09', history: h } };
    } } };
  }, [state, history, oldWorker, { ...ABOUT, ...about }]);
  return page;
}
const openMock = async (page, tab) => {
  await page.goto(`http://snip.test/options/options.html#${tab}`);
  await page.reload();
  await page.waitForSelector('#protection:not([data-state="loading"])');
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(60);
};

mkdirSync(path.join(SHOTS, 'stats'), { recursive: true });
{
  const browser = await chromium.launch();
  for (const scheme of ['light', 'dark']) {
    for (const [suffix, state, width] of [['', FULL, 1100], ['-empty', EMPTY, 1100], ['-small', FULL, 480]]) {
      const page = await mockPage(browser, { state, history: state === EMPTY ? {} : demoHistory(400), width, scheme });
      for (const tab of TABS) {
        await openMock(page, tab);
        await page.screenshot({ path: path.join(SHOTS, `${tab}${suffix}-${scheme}.png`), fullPage: true });
        const wide = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
        if (wide > 0) check(`${tab}${suffix}-${scheme} fits the window`, false, wide);
        const bad = await badText(page);
        if (bad) check(`${tab}${suffix}-${scheme} has no NaN, undefined…`, false, bad);
      }
      await page.close();
    }

    mkdirSync(path.join(SHOTS, 'about'), { recursive: true });
    for (const [name, about] of ABOUT_STATES) {
      for (const width of [1100, 480]) {
        const page = await mockPage(browser, { state: FULL, history: {}, scheme, about, width });
        await openMock(page, 'about');
        if (name === 'move') {
          await page.click('#moveBtn');
          await page.waitForSelector('#moveSteps:not([hidden])');
          await page.waitForTimeout(250);
        }
        await page.screenshot({ path: path.join(SHOTS, 'about', `${name}-${width}-${scheme}.png`), fullPage: true });
        const wide = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
        check(`about ${name} at ${width}px (${scheme}): fits, and no NaN or undefined`, wide <= 0 && !await badText(page), [wide, await badText(page)]);
        await page.close();
      }
    }

    // The chart: fresh install, first day, 7 days, 30 days, 12 months, tooltip
    for (const [name, days, period, state] of [['empty', 0, 7, EMPTY], ['first-day', 1, 7, FULL], ['7-days', 7, 7, FULL],
      ['30-days', 30, 30, FULL], ['12-months', 400, 12, FULL], ['tooltip', 400, 30, FULL], ['old-worker', 0, 7, null]]) {
      // What the v1.1.2 worker answered: no dates, no counters, no getHistory.
      const old = { enabled: true, allowlist: ['b.com', 'a.com'], customBlock: [], totalBlocked: 18342 };
      const page = await mockPage(browser, { state: state || old, history: demoHistory(days), scheme, oldWorker: !state });
      await openMock(page, 'stats');
      await page.click(`#chartPeriod [data-period="${period}"]`);
      await page.mouse.move(0, 0);
      if (name === 'tooltip') await page.locator('.hit').nth(20).hover();
      await page.waitForTimeout(60);
      await page.screenshot({ path: path.join(SHOTS, 'stats', `${name}-${scheme}.png`), fullPage: true });
      const bad = await badText(page);
      check(`chart ${name} (${scheme}): no NaN, undefined or Invalid Date`, !bad, bad);
      if (name === 'old-worker' && scheme === 'light') {
        check('old background worker: – for missing numbers, no "since", a reload note',
          same([await page.innerText('#todayCount'), await page.innerText('#pageCount'), await page.innerText('#youtubeCount'),
            await page.innerText('.total-text')], ['–', '–', '–', 'ads and trackers blocked'])
          && await page.isVisible('#reloadNote') && await page.locator('#allowlistItems li').count() === 2);
      }
      await page.close();
    }
  }

  // Popup, and long numbers in every window size
  mkdirSync(path.join(SHOTS, 'popup'), { recursive: true });
  /** Texts that are wider than their box, cut off, or on more than one line. */
  const overflow = (page) => page.evaluate(() => [...document.querySelectorAll('.title, .stat-num, .wordmark, .stat-label, .btn, nav a')]
    .filter((e) => e.getClientRects().length).filter((e) => {
      const range = document.createRange();
      range.selectNodeContents(e);
      const text = range.getBoundingClientRect();
      const box = e.parentElement.getBoundingClientRect();
      const lines = e.matches('.title, .stat-num') && text.height > parseFloat(getComputedStyle(e).fontSize) * 2;
      return lines || text.left < box.left - 1 || text.right > box.right + 1;
    }).map((e) => `${e.id || e.className}: ${e.textContent.trim()}`));
  const BIG = 1234567;
  for (const scheme of ['light', 'dark']) {
    for (const [name, change] of [['on', {}], ['update', { update: '1.10.12' }], ['paused', { paused: true }], ['off', { enabled: false }],
      ['long', { pageBlocked: 12345, totalBlocked: BIG }], ['longer', { pageBlocked: 12345, totalBlocked: 1234567890 }]]) {
      const page = await mockPage(browser, { width: 320, height: 100, scheme, history: {},
        state: { enabled: true, paused: false, host: 'timesofindia.com', pageBlocked: 47, totalBlocked: 18342, ...change } });
      await page.addInitScript(() => { window.chrome.tabs = { query: async () => [{ id: 1, url: 'https://timesofindia.com/' }] }; });
      await page.goto('http://snip.test/popup/popup.html');
      await page.waitForSelector('#app:not([data-state="loading"])');
      await page.evaluate(() => document.fonts.ready);
      await page.waitForTimeout(350);
      await page.screenshot({ path: path.join(SHOTS, 'popup', `${name}-${scheme}.png`), fullPage: true });
      const bad = await overflow(page);
      check(`popup ${name} (${scheme}): everything fits`, !bad.length
        && await page.evaluate(() => document.documentElement.scrollWidth <= 320), bad);
      await page.close();
    }
  }
  for (const width of [1100, 801, 800, 480, 360]) {
    const page = await mockPage(browser, { width, history: demoHistory(400),
      state: { ...FULL, enabled: false, totalBlocked: BIG, pageBlocked: 12345, blockedToday: BIG, youtubeBlocked: BIG } });
    for (const tab of TABS) {
      await openMock(page, tab);
      const bad = await overflow(page);
      const wide = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
      check(`${tab} at ${width}px with long numbers: everything fits`, !bad.length && wide <= 0, [bad, wide]);
    }
    await openMock(page, 'stats');
    await page.screenshot({ path: path.join(SHOTS, `stats-long-${width}.png`), fullPage: true });
    await page.close();
  }
  {
    const page = await mockPage(browser, { state: FULL, history: demoHistory(7) });
    await openMock(page, 'stats');
    const loaded = await page.evaluate(() => [...document.fonts].map((f) => [f.family.replaceAll('"', ''), f.status]));
    const family = (sel) => page.$eval(sel, (e) => getComputedStyle(e).fontFamily.split(',')[0].replaceAll('"', ''));
    const [[displayFont], [bodyFont]] = loaded;
    check('both bundled fonts load', loaded.length === 2 && loaded.every(([, status]) => status === 'loaded'), loaded);
    const wrong = [];
    for (const sel of ['.wordmark', '#pageTitle', '#powerStatus', '#totalCount', '#todayCount', '#periodTotal']) {
      if (await family(sel) !== displayFont) wrong.push(sel);
    }
    for (const sel of ['nav a', '.btn', '.stat-label', '.chart .axis', '.chart-head h2', '.segmented button', 'input', '#chartTip']) {
      if (await family(sel) !== bodyFont) wrong.push(sel);
    }
    check('display font only for titles and big numbers', !wrong.length, wrong);
    await page.close();
  }

  // Chart behaviour
  const page = await mockPage(browser, { state: FULL, history: demoHistory(400), motion: 'no-preference' });
  await openMock(page, 'allowlist');
  const grow = () => page.evaluate(() => document.querySelector('.chart .marks')
    && getComputedStyle(document.querySelector('.chart .marks')).animationName);
  await page.click('#tab-stats');
  await page.waitForSelector('.chart svg');
  check('bars grow in when first shown', await grow() === 'grow');
  await page.click('[data-period="30"]');
  check('…but not when switching the period', await grow() === 'none' && await page.locator('.hit').count() === 30);
  check('table has the same bars', await page.locator('#chartRows tr').count() === 30
    && await page.innerText('#chartRows tr:last-child') === 'Wed, 9 Dec 2026\t1,204\t145', await page.innerText('#chartRows tr:last-child'));
  const total = Object.entries(demoHistory(30)).reduce((n, [, v]) => n + v.total, 0);
  check('period total and average', await page.innerText('#periodTotal') === total.toLocaleString('en-US')
    && await page.innerText('#periodAverage') === Math.round(total / 30).toLocaleString('en-US'));
  check('svg has a title and a description', /last 30 days/.test(await page.textContent('#chartTitle'))
    && /Bar chart/.test(await page.textContent('#chartDesc')));
  await page.mouse.move(0, 0); // Tab scrolls the page: no bar may end up under the pointer
  await page.locator('[data-period="12"]').focus();
  await page.keyboard.press('Enter');
  await page.keyboard.press('Tab');
  const tip = () => page.locator('#chartTip').evaluate((t) => (t.hidden ? '' : t.innerText.replace(/\s+/g, ' ')));
  check('keyboard: Tab goes to the newest bar', /^December 2026 Total [\d,]+ YouTube [\d,]+$/.test(await tip()), await tip());
  await page.keyboard.press('ArrowLeft');
  check('keyboard: arrows move', (await tip()).startsWith('November 2026'), await tip());
  await page.keyboard.press('Home');
  check('keyboard: Home', (await tip()).startsWith('January 2026'), await tip());
  await page.keyboard.press('Tab');
  await page.waitForTimeout(100);
  check('tooltip closes when the focus leaves', await tip() === '' && await page.evaluate(() => document.activeElement.id) === 'resetStats');
  await page.setViewportSize({ width: 600, height: 720 });
  await page.waitForTimeout(100);
  check('redraws on resize', await page.evaluate(() =>
    document.querySelector('.chart svg').clientWidth === document.getElementById('chart').clientWidth));
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await openMock(page, 'stats');
  check('no animation with reduced motion', await grow() === 'none');
  await page.close();
  await browser.close();
  console.log(`screenshots written to ${SHOTS}`);
}

// ------------------------------------------------------------------ 2. behaviour
const profile = mkdtempSync(path.join(tmpdir(), 'snip-options-'));
const ctx = await chromium.launchPersistentContext(profile, {
  channel: 'chromium', headless: true, acceptDownloads: true,
  // No real network: the websites below are made up, and GitHub can't be reached.
  args: [`--disable-extensions-except=${EXT}`, `--load-extension=${EXT}`, '--host-resolver-rules=MAP * ~NOTFOUND']
});
try {
  await ctx.route(/^https?:/, (r) => r.fulfill({ contentType: 'text/html', body: '<title>x</title>hello' }));
  await ctx.route('https://api.github.com/**', (r) => r.abort());
  const worker = ctx.serviceWorkers()[0] || await ctx.waitForEvent('serviceworker');
  const base = `chrome-extension://${new URL(worker.url()).host}`;
  const site = ctx.pages()[0] || await ctx.newPage();
  const page = await ctx.newPage();
  watch(page);
  const stored = (keys) => worker.evaluate((k) => chrome.storage.local.get(k), keys);
  const store = (v) => worker.evaluate((x) => chrome.storage.local.set(x), v);
  const send = (type, payload = {}) => page.evaluate(async (m) => {
    const r = await chrome.runtime.sendMessage(m);
    if (!r.ok) throw new Error(r.error);
    return r.result;
  }, { type, ...payload });
  const dynamicRules = () => worker.evaluate(async () => (await chrome.declarativeNetRequest.getDynamicRules())
    .map((r) => `${r.action.type} ${r.condition.requestDomains[0]}`).sort());
  const text = (sel) => page.locator(sel).innerText();
  const toastIs = (t) => page.waitForFunction((x) => document.getElementById('toast').textContent.includes(x), t, { timeout: 5000 })
    .then(() => true, () => false);
  const open = async (tab) => {
    await page.goto(`${base}/options/options.html#${tab}`);
    await page.reload();
    await page.waitForSelector('#protection:not([data-state="loading"])');
  };
  const names = (key) => page.locator(`#${key}Items .domain-name`).allInnerTexts();

  // No website open yet, nothing in the lists
  await open('stats');
  const { firstUse } = await stored('firstUse');
  check('first-use date is stored on install', Math.abs(Date.now() - Date.parse(firstUse)) < 120000, firstUse);
  check('"This page" is – without a website tab', await text('#pageCount') === '–');
  await open('allowlist');
  check('empty allowlist text', await text('#allowlistItems .empty') === 'No paused sites yet');
  check('no badge when a list is empty', !(await page.locator('#allowlistCount').isVisible()));

  // Add and remove
  const input = page.locator('form[data-list="allowlist"] input');
  await input.fill('https://www.Example.com/some/page');
  await input.press('Enter');
  check('add a site with Enter', await toastIs('Added example.com'));
  await input.fill('shop.example.org');
  await page.click('form[data-list="allowlist"] button');
  check('add a site with the button', await toastIs('Added shop.example.org'));
  check('newest first', same(await names('allowlist'), ['shop.example.org', 'example.com']), await names('allowlist'));
  const today = new Date().toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
  check('date is shown', await text('#allowlistItems li:first-child .domain-date') === `Paused since ${today}`);
  check('letter badge', await text('#allowlistItems li:first-child .letter') === 'S');
  check('count badge', await text('#allowlistCount') === '2');
  const before = (await stored('allowlistDates')).allowlistDates['example.com'];
  await send('addAllow', { domain: 'example.com' });
  check('adding it again keeps the date', (await stored('allowlistDates')).allowlistDates['example.com'] === before);
  await input.fill('not a domain');
  await input.press('Enter');
  check('invalid domain is refused', await toastIs('is not a valid domain') && (await names('allowlist')).length === 2);
  check('lists stay plain strings in storage', same((await stored('allowlist')).allowlist, ['example.com', 'shop.example.org']));
  await page.getByRole('button', { name: 'Remove shop.example.org' }).focus();
  await page.keyboard.press('Enter');
  check('remove with the keyboard', await toastIs('Removed shop.example.org') && same(await names('allowlist'), ['example.com']));
  check('focus moves to the next row',
    await page.evaluate(() => document.activeElement.getAttribute('aria-label')) === 'Remove example.com');
  check('its date is removed too', same(Object.keys((await stored('allowlistDates')).allowlistDates), ['example.com']));

  await page.click('#tab-custom');
  await page.fill('form[data-list="customBlock"] input', 'tracker.example.net');
  await page.click('form[data-list="customBlock"] button');
  check('block a domain', await toastIs('Added tracker.example.net')
    && await text('#customBlockItems .domain-date') === `Added ${today}` && await text('#customBlockCount') === '1');
  check('blocking rules match the lists',
    same(await dynamicRules(), ['allowAllRequests example.com', 'block tracker.example.net']), await dynamicRules());

  // Pause and resume from the popup keep the dates in step
  await send('setSitePaused', { url: 'https://news.example.in/a', paused: true });
  check('pausing from the popup stores a date', !!(await stored('allowlistDates')).allowlistDates['news.example.in']);
  await send('setSitePaused', { url: 'https://news.example.in/a', paused: false });
  check('resuming removes it', same(Object.keys((await stored('allowlistDates')).allowlistDates), ['example.com']));

  // Entries from before v1.1.3 have no date
  await store({ allowlist: ['example.com', 'old.example.com'] });
  await open('allowlist');
  check('old entry: no date, listed last', same(await names('allowlist'), ['example.com', 'old.example.com'])
    && await page.locator('#allowlistItems li:nth-child(2) .domain-date').count() === 0);

  // Power button
  const power = page.locator('#powerSwitch');
  await power.click();
  await page.waitForSelector('#protection[data-state="off"]');
  check('power off', await power.getAttribute('aria-checked') === 'false' && await text('#powerStatus') === 'Protection off'
    && await text('#powerHint') === 'Click to turn on' && (await dynamicRules()).length === 0
    && await worker.evaluate(async () => (await chrome.declarativeNetRequest.getEnabledRulesets()).length) === 0);
  await power.focus();
  await page.keyboard.press('Space');
  await page.waitForSelector('#protection[data-state="on"]');
  check('power on (keyboard)', await power.getAttribute('aria-checked') === 'true' && await text('#powerStatus') === 'Protected'
    && await text('#powerHint') === 'Click to turn off'
    && await worker.evaluate(async () => (await chrome.declarativeNetRequest.getEnabledRulesets()).length) === 2);

  // Counters
  const real = await worker.evaluate(() => {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  });
  const yesterday = addDays(real, -1);
  await store({ totalBlocked: 1000, youtubeBlocked: 0,
    history: { '2020-01-01': { total: 9, youtube: 0 }, [yesterday]: { total: 500, youtube: 0 } } });
  check('yesterday\'s count is not shown as today\'s', (await send('getSettings')).blockedToday === 0);
  await Promise.all([1, 2, 3, 4].map((count) => send('countYouTubeAds', { count })));
  let s = await send('getSettings');
  check('YouTube ads count in all three totals', same([s.totalBlocked, s.youtubeBlocked, s.blockedToday], [1010, 10, 10]),
    [s.totalBlocked, s.youtubeBlocked, s.blockedToday]);
  const saved = (await stored('history')).history;
  check('history: counted on the local date, old days pruned', same(Object.keys(saved).sort(), [yesterday, real])
    && saved[real].total === 10 && saved[real].youtube === 10 && saved[yesterday].total === 500, saved);
  check('getHistory returns only the days asked for', same(Object.keys((await send('getHistory', { days: 1 })).history), [real])
    && Object.keys((await send('getHistory')).history).length === 2);
  await site.goto('https://site.example/');
  await site.bringToFront();
  await page.bringToFront();
  const siteId = await worker.evaluate(async () => (await chrome.tabs.query({ url: 'https://site.example/*' }))[0].id);
  await worker.evaluate((id) => chrome.storage.session.set({ tabCounts: { [id]: 47 } }), siteId);
  await open('stats');
  check('"This page" shows the site', await text('#pageHost') === 'site.example');
  check('stats page', same([await text('#totalCount'), await text('#pageCount'), await text('#todayCount'), await text('#youtubeCount')],
    ['1,010', '47', '10', '10']), await text('.stats-row'));
  check('chart shows the stored days', await text('#periodTotal') === '510' && await text('#periodAverage') === '255');
  const since = new Date(firstUse).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
  check('"since" date', await text('.total-text') === `ads and trackers blocked since ${since}`, await text('.total-text'));

  // Reset, with its confirmation
  let question = '';
  page.once('dialog', (d) => { question = d.message(); d.dismiss(); });
  await page.click('#resetStats');
  check('reset: the question mentions the history', /history/.test(question), question);
  check('reset: Cancel keeps the counts', await text('#totalCount') === '1,010');
  page.once('dialog', (d) => d.accept());
  await page.click('#resetStats');
  check('reset: OK clears them', await toastIs('Stats reset') && same([await text('#totalCount'), await text('#pageCount'),
    await text('#todayCount'), await text('#youtubeCount')], ['0', '0', '0', '0']), await text('#panel-stats'));
  check('reset: the history is cleared too', same((await stored('history')).history, {}) && await page.isVisible('#chartEmpty'));
  check('first-use date never changes', (await stored('firstUse')).firstUse === firstUse);
  await worker.evaluate(() => chrome.storage.local.remove('firstUse'));
  check('missing first-use date is set on load', !!(await send('getSettings')).firstUse && !!(await stored('firstUse')).firstUse);

  await store({ totalBlocked: null, youtubeBlocked: 'x', history: [1], firstUse: 'soon' });
  s = await send('getSettings');
  check('broken stored values are repaired', same([s.totalBlocked, s.youtubeBlocked, s.blockedToday], [0, 0, 0])
    && !Number.isNaN(Date.parse(s.firstUse)) && same((await stored('history')).history, {}), s);

  // Export → change → import
  await page.click('#tab-backup');
  const [download] = await Promise.all([page.waitForEvent('download'), page.click('#exportBtn')]);
  const file = JSON.parse(readFileSync(await download.path(), 'utf8'));
  check('export', /^snip-settings-\d{4}-\d\d-\d\d\.json$/.test(download.suggestedFilename()) && file.app === 'Snip'
    && same(file.allowlist, ['example.com', 'old.example.com']) && file.allowlistDates['example.com'] === before
    && !!file.customBlockDates['tracker.example.net'], file);
  const importFile = async (data) => {
    await page.evaluate(() => { document.getElementById('toast').textContent = ''; }); // wait for a new message
    const [chooser] = await Promise.all([page.waitForEvent('filechooser'), page.click('#importBtn')]);
    await chooser.setFiles({ name: 'settings.json', mimeType: 'application/json',
      buffer: Buffer.from(typeof data === 'string' ? data : JSON.stringify(data)) });
  };
  await send('removeAllow', { domain: 'example.com' });
  await send('removeCustom', { domain: 'tracker.example.net' });
  await importFile(file);
  check('import brings lists and dates back', await toastIs('Imported 2 allowed and 1 blocked')
    && same((await stored('allowlistDates')).allowlistDates, file.allowlistDates)
    && same((await stored('customBlockDates')).customBlockDates, file.customBlockDates));
  await importFile({ app: 'MyAdBlocker', version: 1, enabled: true, allowlist: ['example.com', 'www.legacy.example'],
    customBlock: ['ads.legacy.example'], totalBlocked: 321 });
  check('import of an old myadblocker-settings file', await toastIs('Imported 2 allowed and 1 blocked')
    && same((await stored('allowlist')).allowlist, ['example.com', 'legacy.example'])
    && same((await stored('allowlistDates')).allowlistDates, { 'example.com': before })
    && (await stored('totalBlocked')).totalBlocked === 321);
  await importFile({ allowlist: ['a.example'], allowlistDates: { 'a.example': '<b>soon</b>', 'x.example': before } });
  check('bad or stray dates in a file are ignored', await toastIs('Imported 1 allowed and 0 blocked')
    && same((await stored('allowlistDates')).allowlistDates, {}));
  await importFile('not json');
  check('a broken file changes nothing', await toastIs('Import failed') && same((await stored('allowlist')).allowlist, ['a.example']));

  // Tabs: click, keyboard, back/forward, unknown hash
  const shown = async () => {
    await page.waitForTimeout(80);
    return page.evaluate(() => ({
      hash: location.hash.slice(1),
      panels: [...document.querySelectorAll('.panel')].filter((p) => p.checkVisibility()).map((p) => p.id.slice(6)),
      selected: [...document.querySelectorAll('[role=tab][aria-selected=true]')].map((t) => t.id.slice(4)),
      title: document.getElementById('pageTitle').textContent, doc: document.title
    }));
  };
  const isTab = async (name, key, title) => {
    const got = await shown();
    check(name, same(got, { hash: key, panels: [key], selected: [key], title, doc: `Snip · ${title}` }), got);
  };
  await open('allowlist');
  await isTab('opens on #allowlist', 'allowlist', 'Allowlist');
  await page.click('#tab-custom');
  await isTab('click a tab', 'custom', 'Custom rules');
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('Enter');
  await isTab('arrow + Enter', 'stats', 'Stats');
  await page.keyboard.press('End');
  await page.keyboard.press('Space');
  await isTab('End + Space', 'about', 'About');
  check('offline: no version found, no error, only one automatic try', same(await page.evaluate(async () => {
    const { result } = await chrome.runtime.sendMessage({ type: 'getUpdateState' });
    return [result.available, result.checkedAt, result.problem];
  }), [null, null, null]) && !!(await stored('update')).update.triedAt);
  await page.click('#checkBtn');
  check('offline: "Check for updates" says so', await toastIs('Couldn\'t reach GitHub'));
  await page.uncheck('#autoCheck');
  await page.waitForTimeout(100);
  check('automatic checks can be switched off', (await stored('autoUpdateCheck')).autoUpdateCheck === false);
  await page.goBack();
  await isTab('back', 'stats', 'Stats');
  await page.goForward();
  await isTab('forward', 'about', 'About');
  await page.evaluate(() => { location.hash = 'nothing'; });
  check('unknown hash shows the allowlist', same((await shown()).panels, ['allowlist']));

  // Tab key order on the Backup page: every control can be reached
  await open('backup');
  const order = [];
  for (let i = 0; i < 4; i++) {
    await page.keyboard.press('Tab');
    order.push(await page.evaluate(() => document.activeElement.id));
  }
  check('Tab key order', same(order, ['tab-backup', 'powerSwitch', 'exportBtn', 'importBtn']), order);

  check('no console errors', problems.length === 0, problems);
} finally {
  await ctx.close();
  rmSync(profile, { recursive: true, force: true });
}

console.log(failed ? `\n✗ ${failed} check(s) failed` : '\n✓ all checks passed');
process.exit(failed ? 1 : 0);
