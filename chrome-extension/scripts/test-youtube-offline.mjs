#!/usr/bin/env node
/**
 * Offline test of the YouTube ad removal (content/youtube-main.js +
 * content/youtube.js) with the real extension loaded in Chromium.
 * youtube.com is NOT contacted: Playwright answers every request with
 * fixtures, so the result is exact and repeatable.
 *
 *   npx -y -p playwright node scripts/test-youtube-offline.mjs
 *   (needs Playwright's Chromium: npx playwright install chromium)
 *
 * Checks every way the data can arrive (page globals, JSON.parse, fetch,
 * Response.json/text, XMLHttpRequest), that the video data is untouched,
 * that the wrappers look native, that removed ads are counted, and that
 * nothing is touched when protection is off or youtube.com is paused.
 */
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const EXT = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');

async function loadPlaywright() {
  try {
    return await import('playwright');
  } catch {
    const dir = process.env.PLAYWRIGHT_DIR; // folder containing node_modules/playwright
    if (!dir) throw new Error('Playwright not found: run with npx -p playwright, or set PLAYWRIGHT_DIR');
    return createRequire(path.join(dir, 'x.js'))('playwright');
  }
}

const AD_FIELDS = {
  adPlacements: [{ adPlacementRenderer: { kind: 'AD_PLACEMENT_KIND_START' } }, { adPlacementRenderer: {} }],
  playerAds: [{ playerLegacyDesktopWatchAdsRenderer: {} }],
  adSlots: [{ adSlotRenderer: {} }],
  adBreakHeartbeatParams: 'xyz'
};
const playerResponse = (id) => ({
  responseContext: { serviceTrackingParams: [] },
  playabilityStatus: { status: 'OK' },
  // An ad-looking key inside streamingData must survive: it's never entered.
  streamingData: { formats: [{ itag: 18, url: 'https://x.googlevideo.com/videoplayback' }], adPlacements: 'canary' },
  videoDetails: { videoId: id, lengthSeconds: '212' },
  captions: { playerCaptionsTracklistRenderer: {} },
  ...structuredClone(AD_FIELDS)
});
const feed = () => ({
  responseContext: {},
  contents: {
    items: [
      { richItemRenderer: { content: { adSlotRenderer: { id: 'ad' } } } },
      { richItemRenderer: { content: { videoRenderer: { videoId: 'v1' } } } },
      { promotedSparklesWebRenderer: {} },
      { videoRenderer: { videoId: 'v2' } },
      { searchPyvRenderer: { ads: [] } }
    ],
    statementBannerRenderer: {}
  }
});

const PAGE = `<!doctype html><html><head><title>fixture</title>
<script>var ytInitialPlayerResponse = ${JSON.stringify(playerResponse('initial'))};</script>
<script>var ytInitialData = ${JSON.stringify(feed())};</script>
</head><body><div id="movie_player" class="html5-video-player"><video></video></div></body></html>`;

let failures = 0;
const check = (cond, label, extra = '') => {
  console.log(`  ${cond ? 'ok  ' : 'FAIL'} ${label}${!cond && extra ? `  (${extra})` : ''}`);
  if (!cond) failures++;
};

const { chromium } = await loadPlaywright();
const profile = mkdtempSync(path.join(tmpdir(), 'snip-yt-offline-'));
const context = await chromium.launchPersistentContext(profile, {
  headless: false,
  args: [`--disable-extensions-except=${EXT}`, `--load-extension=${EXT}`,
    '--host-resolver-rules=MAP * ~NOTFOUND']
});

try {
  await context.route('**/*', (route) => {
    const url = route.request().url();
    if (/youtube\.com\/youtubei\/v1\/player/.test(url)) {
      return route.fulfill({ contentType: 'application/json', body: JSON.stringify(playerResponse('fetched')) });
    }
    if (/youtube\.com\/youtubei\/v1\/browse/.test(url)) {
      return route.fulfill({ contentType: 'application/json', body: JSON.stringify(feed()) });
    }
    if (/youtube\.com\/other\.json/.test(url)) {
      return route.fulfill({ contentType: 'application/json', body: JSON.stringify(playerResponse('other')) });
    }
    if (/youtube\.com\/fixture/.test(url)) return route.fulfill({ contentType: 'text/html', body: PAGE });
    return route.fulfill({ status: 204, body: '' });
  });

  let [sw] = context.serviceWorkers();
  if (!sw) sw = await context.waitForEvent('serviceworker');
  const storage = (v) => sw.evaluate((x) => chrome.storage.local.set(x), v);
  const total = () => sw.evaluate(() => chrome.storage.local.get({ totalBlocked: 0 }).then((s) => s.totalBlocked));
  // Counts are batched (0.5 s in the page, 0.75 s in the service worker).
  async function settledTotal() {
    let last = -1;
    for (let i = 0; i < 20; i++) {
      await new Promise((r) => setTimeout(r, 250));
      const t = await total();
      if (t === last && i >= 8) return t;
      last = t;
    }
    return last;
  }

  async function probe() {
    const page = await context.newPage();
    await page.goto('https://www.youtube.com/fixture');
    await page.waitForTimeout(300);
    const r = await page.evaluate(async () => {
      const ad = (o) => !!o && ['adPlacements', 'playerAds', 'adSlots', 'adBreakHeartbeatParams'].some((k) => k in o);
      const out = {};
      out.attr = document.documentElement.getAttribute('data-snip-yt');
      out.initial = ad(window.ytInitialPlayerResponse);
      out.initialVideo = window.ytInitialPlayerResponse.videoDetails?.videoId === 'initial'
        && window.ytInitialPlayerResponse.streamingData.adPlacements === 'canary'
        && !!window.ytInitialPlayerResponse.captions;
      const items = window.ytInitialData.contents.items;
      out.feedItems = items.length;
      out.feedBanner = 'statementBannerRenderer' in window.ytInitialData.contents;
      out.parse = ad(JSON.parse(JSON.stringify({ responseContext: {}, adPlacements: [1], videoDetails: { videoId: 'p' } })));
      out.parseOther = 'adPlacements' in JSON.parse('{"adPlacements":[1]}') === false; // looks like YT data too
      out.parsePlain = JSON.parse('{"a":1,"b":[2]}').b[0] === 2;
      out.fetchJson = ad(await (await fetch('/youtubei/v1/player?prettyPrint=false', { method: 'POST' })).json());
      const resp = await fetch('/youtubei/v1/player');
      out.fetchUrlKept = resp.url.endsWith('/youtubei/v1/player');
      out.fetchText = ad(JSON.parse(await resp.text()));
      out.fetchRequestObj = ad(await (await fetch(new Request('/youtubei/v1/player'))).json());
      out.fetchFeed = (await (await fetch('/youtubei/v1/browse')).json()).contents.items.length;
      out.fetchOther = ad(await (await fetch('/other.json')).json()); // not an ad endpoint: untouched
      out.xhrText = await new Promise((res) => {
        const x = new XMLHttpRequest();
        x.open('POST', '/youtubei/v1/player');
        x.onload = () => res(ad(JSON.parse(x.responseText)) || ad(JSON.parse(x.response)));
        x.send('{}');
      });
      out.xhrJson = await new Promise((res) => {
        const x = new XMLHttpRequest();
        x.open('GET', '/youtubei/v1/player');
        x.responseType = 'json';
        x.onload = () => res(ad(x.response));
        x.send();
      });
      out.native = {
        fetch: Function.prototype.toString.call(fetch),
        parse: JSON.parse.toString(),
        parseLen: JSON.parse.length,
        fetchName: fetch.name,
        toString: Function.prototype.toString.toString(),
        open: XMLHttpRequest.prototype.open.toString(),
        getter: Object.getOwnPropertyDescriptor(XMLHttpRequest.prototype, 'responseText').get.toString()
      };
      return out;
    });
    await page.waitForTimeout(800); // counts leave the page after 0.5 s
    await page.close();
    return r;
  }

  // ---- protection on --------------------------------------------------------
  await storage({ enabled: true, allowlist: [], totalBlocked: 0 });
  console.log('Protection ON');
  let r = await probe();
  check(r.attr === 'on', 'state passed to the page (data-snip-yt=on)', r.attr);
  check(!r.initial, 'ytInitialPlayerResponse: ad fields removed');
  check(r.initialVideo, 'videoDetails, captions and streamingData untouched');
  check(r.feedItems === 2 && !r.feedBanner, 'ytInitialData: feed ads removed, videos kept', `${r.feedItems} items`);
  check(!r.parse, 'JSON.parse: player data cleaned');
  check(r.parseOther, 'JSON.parse: bare ad object cleaned too');
  check(r.parsePlain, 'JSON.parse: other JSON unchanged');
  check(!r.fetchJson, 'fetch + Response.json: cleaned');
  check(!r.fetchText && r.fetchUrlKept, 'fetch + Response.text: cleaned, response.url kept');
  check(!r.fetchRequestObj, 'fetch(new Request(...)): cleaned');
  check(r.fetchFeed === 2, 'fetch /browse: feed ads removed', r.fetchFeed);
  check(r.fetchOther, 'fetch to a non-API URL: untouched');
  check(!r.xhrText, 'XMLHttpRequest responseText/response: cleaned');
  check(!r.xhrJson, 'XMLHttpRequest responseType=json: cleaned');
  check(r.native.fetch === 'function fetch() { [native code] }', 'fetch looks native', r.native.fetch);
  check(r.native.parse === 'function parse() { [native code] }' && r.native.parseLen === 2,
    'JSON.parse looks native (name, length)', r.native.parse);
  check(r.native.toString === 'function toString() { [native code] }', 'toString looks native');
  check(r.native.open === 'function open() { [native code] }', 'XHR.open looks native', r.native.open);
  check(/^function get responseText\(\) \{ \[native code\] \}$/.test(r.native.getter), 'XHR getter looks native', r.native.getter);
  const counted = await settledTotal();
  check(counted > 0, `removed ads counted in Snip's total (${counted})`);

  // ---- protection off ---------------------------------------------------------
  await storage({ enabled: false, totalBlocked: 0 });
  console.log('Protection OFF');
  r = await probe();
  check(r.attr === 'off', 'state passed to the page (data-snip-yt=off)', r.attr);
  check(r.initial && r.feedItems === 5, 'page data untouched');
  check(r.fetchJson && r.xhrText && r.xhrJson, 'fetch/XHR untouched');
  check(await settledTotal() === 0, 'nothing counted');

  // ---- youtube.com paused -------------------------------------------------------
  await storage({ enabled: true, allowlist: ['youtube.com'], totalBlocked: 0 });
  console.log('youtube.com paused');
  r = await probe();
  check(r.attr === 'off', 'state passed to the page (data-snip-yt=off)', r.attr);
  check(r.initial && r.feedItems === 5 && r.fetchJson && r.xhrText, 'nothing touched');
  check(await settledTotal() === 0, 'nothing counted');

  await storage({ enabled: true, allowlist: [] });
} finally {
  await context.close();
  rmSync(profile, { recursive: true, force: true });
}

console.log(failures ? `${failures} FAILED` : 'ALL PASSED');
process.exit(failures ? 1 : 0);
