#!/usr/bin/env node
/**
 * Live test on the real youtube.com: Chromium (headed) with Snip loaded.
 *
 *   npx -y -p playwright node scripts/test-youtube-live.mjs [screenshots-dir]
 *   (needs Playwright's Chromium: npx playwright install chromium)
 *
 * For several videos that normally have pre-roll ads, the home page and a
 * search page it checks, with protection ON:
 *   - the player never gets the `ad-showing` class,
 *   - the main video plays (the time it took is reported: YouTube's server
 *     sometimes holds the video back for about as long as the removed ads
 *     would have run; that is its anti-ad-blocker measure, not a page error),
 *   - no ad overlay / feed / search ad is visible,
 *   - (for information) whether YouTube's raw responses contained ads, so a
 *     pass means "removed", not "there were none".
 * Then, through the real popup, it turns protection OFF and pauses
 * youtube.com, and checks that Snip leaves YouTube alone.
 *
 * YouTube changes often and serves ads randomly, so read the report rather
 * than only the exit code. Screenshots go to screenshots/youtube/.
 */
import { mkdirSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const EXT = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const SHOTS = process.argv[2] || path.join(EXT, '..', 'screenshots', 'youtube');
mkdirSync(SHOTS, { recursive: true });

async function loadPlaywright() {
  try {
    return await import('playwright');
  } catch {
    const dir = process.env.PLAYWRIGHT_DIR;
    if (!dir) throw new Error('Playwright not found: run with npx -p playwright, or set PLAYWRIGHT_DIR');
    return createRequire(path.join(dir, 'x.js'))('playwright');
  }
}

// Popular music videos (usually pre-roll ads) + one long video from search.
const VIDEOS = [
  ['despacito', 'kJQP7kiw5Fk'],
  ['shape-of-you', 'JGwWNGJdvx8'],
  ['see-you-again', 'RgKAFK5djSk'],
  ['uptown-funk', 'OPf0YbXqDm0'],
  ['gangnam-style', '9bZkp7q19f0']
];
const SEARCH = 'full documentary';
// Ad elements that must never be visible with protection on.
const AD_SELECTORS = [
  '.ytp-ad-overlay-container', '.ytp-ad-image-overlay', '.ytp-ad-text-overlay', '.ytp-ad-player-overlay',
  '.ytp-ad-player-overlay-layout', '#player-ads', '#masthead-ad', 'ytd-ad-slot-renderer',
  'ytd-in-feed-ad-layout-renderer', 'ytd-promoted-sparkles-web-renderer', 'ytd-promoted-video-renderer',
  'ytd-search-pyv-renderer', 'ytd-display-ad-renderer', 'ytd-banner-promo-renderer',
  'ytd-statement-banner-renderer', 'ytd-companion-slot-renderer', 'ytd-action-companion-ad-renderer',
  'ytd-video-masthead-ad-v3-renderer', 'ytd-merch-shelf-renderer'
];

// Runs in every page before YouTube: records every time a player shows an ad.
const RECORDER = () => {
  window.__snipTest = { adShows: 0, firstAdAt: null, start: performance.now() };
  const seen = new WeakSet();
  new MutationObserver((muts) => {
    for (const m of muts) {
      const el = m.target;
      if (el.classList?.contains('html5-video-player')) {
        const ad = el.classList.contains('ad-showing') || el.classList.contains('ad-interrupting');
        if (ad && !seen.has(el)) {
          seen.add(el);
          window.__snipTest.adShows++;
          window.__snipTest.firstAdAt ??= performance.now() - window.__snipTest.start;
        }
        if (!ad) seen.delete(el);
      }
    }
  }).observe(document, { attributes: true, attributeFilter: ['class'], subtree: true });
};

const results = [];
let failures = 0;
const check = (cond, label, extra = '') => {
  console.log(`    ${cond ? 'ok  ' : 'FAIL'} ${label}${extra ? `  (${extra})` : ''}`);
  if (!cond) failures++;
  return cond;
};

const { chromium } = await loadPlaywright();
const profile = mkdtempSync(path.join(tmpdir(), 'snip-yt-live-'));
const context = await chromium.launchPersistentContext(profile, {
  headless: false,
  viewport: { width: 1280, height: 860 },
  locale: 'en-US',
  args: [
    `--disable-extensions-except=${EXT}`,
    `--load-extension=${EXT}`,
    '--autoplay-policy=no-user-gesture-required'
  ]
});
await context.addInitScript(RECORDER);

let [sw] = context.serviceWorkers();
if (!sw) sw = await context.waitForEvent('serviceworker');
const extId = new URL(sw.url()).host;
const total = () => sw.evaluate(() => chrome.storage.local.get({ totalBlocked: 0 }).then((s) => s.totalBlocked));

/** Accept nothing: click "Reject all" on Google's consent page if it shows. */
async function handleConsent(page) {
  for (const label of ['Reject all', 'Reject the use of cookies and other data for the purposes described']) {
    const btn = page.getByRole('button', { name: label }).first();
    if (await btn.isVisible().catch(() => false)) {
      await btn.click();
      await page.waitForLoadState('domcontentloaded');
      return true;
    }
  }
  return false;
}

/** Raw network responses: did YouTube send ads (before Snip removed them)? */
function watchRaw(page) {
  const raw = { ads: false, player: 0 };
  page.on('response', async (res) => {
    const url = res.url();
    const isDoc = res.request().resourceType() === 'document' && /youtube\.com\/(watch|results|$)/.test(url);
    if (!isDoc && !/\/youtubei\/v1\/(player|next|browse|search)/.test(url)) return;
    try {
      const body = await res.text();
      if (/"(adPlacements|playerAds|adSlotRenderer|adSlots)"/.test(body)) raw.ads = true;
      if (/\/youtubei\/v1\/player/.test(url)) raw.player++;
    } catch {
      /* body gone (navigation) */
    }
  });
  return raw;
}

async function visibleAds(page) {
  return page.evaluate((sels) => {
    const vis = (el) => {
      const r = el.getBoundingClientRect();
      const cs = getComputedStyle(el);
      return r.width > 1 && r.height > 1 && cs.display !== 'none' && cs.visibility !== 'hidden';
    };
    const found = [];
    for (const s of sels) for (const el of document.querySelectorAll(s)) if (vis(el)) found.push(s);
    // "Sponsored" labels in feeds and search results
    for (const b of document.querySelectorAll('ytd-badge-supported-renderer, .badge-shape-wiz__text, badge-shape')) {
      if (/^\s*Sponsored\s*$/i.test(b.textContent) && vis(b)) found.push('Sponsored badge');
    }
    return [...new Set(found)];
  }, AD_SELECTORS);
}

async function attachedAds(page) {
  return page.evaluate((sels) => sels.filter((s) => document.querySelector(s)), AD_SELECTORS);
}

/** Open a video; wait until the main video plays (or 25 s). */
async function testVideo(page, name, url, mode) {
  const raw = watchRaw(page);
  const t0 = Date.now();
  await page.goto(url, { waitUntil: 'domcontentloaded' });
  if (await handleConsent(page)) await page.goto(url, { waitUntil: 'domcontentloaded' });
  let state = null;
  const deadline = Date.now() + 45_000;
  while (Date.now() < deadline) {
    state = await page.evaluate(() => {
      const p = document.querySelector('#movie_player');
      const v = p?.querySelector('video');
      return {
        ad: !!p && (p.classList.contains('ad-showing') || p.classList.contains('ad-interrupting')),
        time: v?.currentTime ?? 0,
        duration: v?.duration ?? 0,
        paused: v?.paused ?? true,
        muted: v?.muted,
        rate: v?.playbackRate,
        error: [...document.querySelectorAll('.ytp-error, yt-playability-error-supported-renderers')]
          .filter((e) => e.getClientRects().length).map((e) => e.innerText.trim()).join(' ').slice(0, 120),
        adShows: window.__snipTest?.adShows ?? 0,
        attr: document.documentElement.getAttribute('data-snip-yt'),
        pageAds: !!window.ytInitialPlayerResponse
          && ['adPlacements', 'playerAds', 'adSlots'].some((k) => k in window.ytInitialPlayerResponse)
      };
    }).catch(() => null);
    if (state && !state.ad && state.time > 1.5) break;
    if (state?.error) break;
    await page.waitForTimeout(250);
  }
  const playMs = Date.now() - t0;
  // Let it play a bit more: mid-roll/late pre-roll ads would show up here.
  await page.waitForTimeout(mode === 'on' ? 4000 : 6000);
  const after = await page.evaluate(() => {
    const p = document.querySelector('#movie_player');
    const v = p?.querySelector('video');
    return {
      ad: !!p && p.classList.contains('ad-showing'),
      time: v?.currentTime ?? 0,
      muted: v?.muted,
      rate: v?.playbackRate,
      adShows: window.__snipTest?.adShows ?? 0
    };
  }).catch(() => ({}));
  await page.mouse.move(5, 5);
  await page.screenshot({ path: path.join(SHOTS, `${name}-${mode}.png`) });
  const visible = await visibleAds(page);
  const r = { name, mode, playMs, ...state, after, rawAds: raw.ads, visible };
  results.push(r);
  return r;
}

async function testFeed(page, name, url, mode) {
  const raw = watchRaw(page);
  await page.goto(url, { waitUntil: 'domcontentloaded' });
  if (await handleConsent(page)) await page.goto(url, { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(5000);
  await page.mouse.wheel(0, 1800);
  await page.waitForTimeout(2500);
  await page.mouse.wheel(0, -1800);
  await page.waitForTimeout(800);
  await page.screenshot({ path: path.join(SHOTS, `${name}-${mode}.png`) });
  const r = { name, mode, rawAds: raw.ads, visible: await visibleAds(page), attached: await attachedAds(page) };
  results.push(r);
  return r;
}

/** Use the real popup (the toolbar button's page) on the YouTube tab. */
async function popup(ytPage, action) {
  await ytPage.bringToFront();
  const pop = await context.newPage();
  await pop.goto(`chrome-extension://${extId}/popup/popup.html`);
  // The popup acts on the active tab of its window: make YouTube active again
  // and reload the popup so it picks that tab, like a real toolbar click.
  await ytPage.bringToFront();
  await pop.reload();
  await pop.waitForSelector('#app:not([data-state="loading"])');
  const host = await pop.textContent('#hostName');
  if (action === 'off') await pop.click('#powerSwitch');
  if (action === 'pause') await pop.click('#pauseBtn');
  if (action === 'on') await pop.click('#powerSwitch');
  await pop.waitForTimeout(800);
  const status = await pop.textContent('#statusText');
  await pop.screenshot({ path: path.join(SHOTS, `popup-${action}.png`) });
  await pop.close();
  return { host: host.trim(), status: status.trim() };
}

async function main() {
  const page = await context.newPage();
  await page.goto('https://www.youtube.com/', { waitUntil: 'domcontentloaded' });
  await handleConsent(page);

  // A long video: the first result over 30 minutes for SEARCH.
  await page.goto(`https://www.youtube.com/results?search_query=${encodeURIComponent(SEARCH)}`);
  await page.waitForSelector('ytd-video-renderer', { timeout: 20000 }).catch(() => {});
  const longId = await page.evaluate(() => {
    for (const v of document.querySelectorAll('ytd-video-renderer')) {
      const t = v.querySelector('badge-shape, #time-status, .badge-shape-wiz__text, ytd-thumbnail-overlay-time-status-renderer')?.textContent?.trim() || '';
      const parts = t.split(':').map(Number);
      const secs = parts.reduce((a, b) => a * 60 + b, 0);
      const href = v.querySelector('a#thumbnail, a#video-title')?.getAttribute('href') || '';
      const id = new URLSearchParams(href.split('?')[1] || '').get('v');
      if (id && parts.length >= 2 && secs > 1800) return id;
    }
    return null;
  });
  const videos = [...VIDEOS, ...(longId ? [['long-video', longId]] : [])];
  console.log(`Long video from search: ${longId || 'none found'}`);

  // ---------------- Protection ON ----------------
  console.log('\n== Protection ON ==');
  const before = await total();
  for (const [name, id] of videos) {
    const r = await testVideo(page, name, `https://www.youtube.com/watch?v=${id}`, 'on');
    console.log(`  ${name} (${id}): YouTube sent ads: ${r.rawAds ? 'yes' : 'no'}, played after ${(r.playMs / 1000).toFixed(1)} s`);
    check(r.attr === 'on', 'Snip active on the page');
    check(!r.pageAds, 'no ad fields left in the player data');
    check(r.adShows === 0 && (r.after?.adShows ?? 0) === 0, 'player never showed an ad (no ad-showing class)',
      r.adShows ? `${r.adShows}x` : '');
    check(!r.error, 'no playback error', r.error);
    check(r.time > 1.5, 'main video plays', `after ${(r.playMs / 1000).toFixed(1)} s`);
    if (r.time > 1.5 && r.playMs > 5000) console.log(`    note YouTube's server held the video back ${(r.playMs / 1000).toFixed(1)} s (its penalty for not playing the ad)`);
    check((r.after?.time ?? 0) > r.time && !r.after?.muted && r.after?.rate === 1, 'still playing, not muted, normal speed',
      `t=${r.after?.time?.toFixed(1)} muted=${r.after?.muted} rate=${r.after?.rate}`);
    check(r.visible.length === 0, 'no ad overlays visible', r.visible.join(', '));
  }
  for (const [name, url] of [
    ['home', 'https://www.youtube.com/'],
    ['search', `https://www.youtube.com/results?search_query=${encodeURIComponent('best laptop 2026')}`]
  ]) {
    const r = await testFeed(page, name, url, 'on');
    console.log(`  ${name}: YouTube sent ads: ${r.rawAds ? 'yes' : 'no'}`);
    check(r.visible.length === 0, 'no feed/search ads visible', r.visible.join(', '));
  }
  await page.waitForTimeout(2500);
  const counted = (await total()) - before;
  console.log(`  Snip counted ${counted} blocked YouTube ads/requests in this run`);

  // ---------------- Protection OFF (popup switch) ----------------
  console.log('\n== Protection OFF (popup switch) ==');
  const off = await popup(page, 'off');
  console.log(`  popup: host ${off.host}, status "${off.status}"`);
  check(/not protected|off/i.test(off.status), 'popup shows protection off', off.status);
  for (const [name, id] of videos.slice(0, 3)) {
    const r = await testVideo(page, name, `https://www.youtube.com/watch?v=${id}`, 'off');
    console.log(`  ${name}: YouTube sent ads: ${r.rawAds ? 'yes' : 'no'}; ads in player data: ${r.pageAds ? 'yes' : 'no'}; player showed ads: ${Math.max(r.adShows, r.after?.adShows ?? 0)}x`);
    check(r.attr === 'off', 'Snip tells the page it is off');
    check(!r.rawAds || r.pageAds, 'ad data left untouched');
  }
  const homeOff = await testFeed(page, 'home', 'https://www.youtube.com/', 'off');
  console.log(`  home: ad elements present: ${homeOff.attached.join(', ') || 'none'}`);

  // ---------------- youtube.com paused (popup button) ----------------
  console.log('\n== youtube.com paused (popup) ==');
  const on = await popup(page, 'on');
  check(/protected/i.test(on.status) && !/not/i.test(on.status), 'popup: protection back on', on.status);
  await page.reload();
  const paused = await popup(page, 'pause');
  console.log(`  popup: host ${paused.host}, status "${paused.status}"`);
  check(paused.host.includes('youtube.com'), 'popup acted on the YouTube tab', paused.host);
  for (const [name, id] of videos.slice(0, 3)) {
    const r = await testVideo(page, name, `https://www.youtube.com/watch?v=${id}`, 'paused');
    console.log(`  ${name}: YouTube sent ads: ${r.rawAds ? 'yes' : 'no'}; ads in player data: ${r.pageAds ? 'yes' : 'no'}; player showed ads: ${Math.max(r.adShows, r.after?.adShows ?? 0)}x`);
    check(r.attr === 'off', 'Snip tells the page it is off (paused)');
    check(!r.rawAds || r.pageAds, 'ad data left untouched');
  }
  // Resume, so the profile ends clean (it's deleted anyway).
  await popup(page, 'pause');
}

try {
  await main();
} catch (err) {
  failures++;
  console.log('ERROR', err);
} finally {
  await context.close();
  rmSync(profile, { recursive: true, force: true });
}
const waits = results.filter((r) => r.mode === 'on' && 'playMs' in r).map((r) => r.playMs / 1000);
if (waits.length) console.log(`\nProtection ON: videos started after ${waits.map((w) => w.toFixed(1)).join(', ')} s.`);
const offAds = results.filter((r) => r.mode !== 'on' && (r.adShows || r.after?.adShows)).length;
console.log(`\nWith Snip off/paused, the player showed ads on ${offAds} of ${results.filter((r) => r.mode !== 'on' && 'playMs' in r).length} videos.`);
console.log(failures ? `${failures} FAILED` : 'ALL PASSED');
process.exit(failures ? 1 : 0);
