#!/usr/bin/env node
/**
 * website-screenshots.mjs: the extension screenshots on the website.
 *
 *   PLAYWRIGHT_DIR=<folder with node_modules/playwright> node design/website-screenshots.mjs [out folder]
 *
 * Opens the real popup and options page (Stats tab) in dark mode, with a
 * mocked chrome API and the same demo numbers as the approved design, and
 * saves 2x PNGs: extension-popup.png and extension-stats.png. Then run
 * design/website-images.sh to make the WebP and PNG files in website/images/.
 *
 * The app's Dashboard is captured from the real Snip.app: see
 * design/website-images.sh.
 *
 * Also renders the sharing image, website/images/social.png (1200×630), from
 * design/website-social.html.
 */
import { mkdirSync, readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { addDays } from '../chrome-extension/lib/stats.js';

const ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const EXT = path.join(ROOT, 'chrome-extension');
const OUT = path.resolve(process.argv[2] || path.join(ROOT, 'design', 'website', 'shots'));
async function loadPlaywright() {
  try {
    return await import('playwright');
  } catch {
    const dir = process.env.PLAYWRIGHT_DIR; // folder containing node_modules/playwright
    if (!dir) throw new Error('Playwright not found: set PLAYWRIGHT_DIR to a folder with node_modules/playwright');
    return createRequire(path.join(dir, 'x.js'))('playwright');
  }
}
const { chromium } = await loadPlaywright();

const NOW = '2026-12-09T12:00:00Z';
const STATE = {
  enabled: true, paused: false, host: 'timesofindia.com',
  allowlist: ['bank.example.in', 'github.com', 'youtube.com'], customBlock: ['ads.example.net', 'metrics.shop.com'],
  allowlistDates: {}, customBlockDates: {},
  totalBlocked: 18342, youtubeBlocked: 145, blockedToday: 1204, pageBlocked: 47, pageHost: 'timesofindia.com',
  firstUse: '2026-12-09T12:00:00Z'
};

/** 30 days of made-up history up to 9 Dec 2026, the same every time. */
function history() {
  const h = {};
  for (let i = 0; i < 30; i++) {
    const total = i === 0 ? 1204 : Math.round(900 + 700 * Math.sin(i * 1.7) + 500 * Math.sin(i / 9) ** 2);
    h[addDays('2026-12-09', -i)] = { total, youtube: i === 0 ? 145 : Math.round(total * (0.1 + 0.08 * Math.sin(i))) };
  }
  return h;
}

async function open(browser, url, { width, height, tabs = false }) {
  const page = await browser.newPage({
    viewport: { width, height }, colorScheme: 'dark', deviceScaleFactor: 2, reducedMotion: 'reduce', locale: 'en-GB'
  });
  page.on('pageerror', (e) => { throw e; });
  await page.route('http://snip.test/**', (route) =>
    route.fulfill({ path: path.join(EXT, decodeURIComponent(new URL(route.request().url()).pathname)) }));
  await page.clock.setFixedTime(new Date(NOW));
  await page.addInitScript(([s, h]) => {
    window.chrome = {
      runtime: { sendMessage: async ({ type }) => {
        if (type === 'getHistory') return { ok: true, result: { today: '2026-12-09', history: h } };
        if (type === 'getUpdateState') return { ok: true, result: { version: '1.5.0', available: null } };
        return { ok: true, result: s };
      } },
      tabs: { query: async () => [{ id: 1, url: 'https://timesofindia.com/' }] }
    };
  }, [STATE, history()]);
  await page.goto(url);
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(400);
  return page;
}

mkdirSync(OUT, { recursive: true });
const browser = await chromium.launch();

// Popup: its natural size (320 px wide)
{
  const page = await open(browser, 'http://snip.test/popup/popup.html', { width: 320, height: 100 });
  await page.waitForSelector('#app:not([data-state="loading"])');
  await page.screenshot({ path: path.join(OUT, 'extension-popup.png'), fullPage: true });
  await page.close();
}

// Options page, Stats tab
{
  const [width, height] = (process.env.STATS_SIZE || '1100x720').split('x').map(Number);
  const page = await open(browser, 'http://snip.test/options/options.html#stats', { width, height });
  await page.waitForSelector('#protection:not([data-state="loading"])');
  await page.mouse.move(0, 0);
  await page.screenshot({ path: path.join(OUT, 'extension-stats.png') });
  await page.close();
}

// Sharing image (Open Graph / Twitter), 1200×630 at 1x as the sites expect
{
  const page = await browser.newPage({ viewport: { width: 1200, height: 630 }, deviceScaleFactor: 1, reducedMotion: 'reduce' });
  await page.goto(`file://${path.join(ROOT, 'design', 'website-social.html')}`);
  const { url } = JSON.parse(readFileSync(path.join(ROOT, 'design', 'website.json'), 'utf8'));
  await page.evaluate((u) => { document.getElementById('url').textContent = u.replace(/^https:\/\//, '').replace(/\/$/, ''); }, url);
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: path.join(ROOT, 'website', 'images', 'social.png') });
  await page.close();
}

await browser.close();
console.log('wrote', OUT, 'and website/images/social.png');
