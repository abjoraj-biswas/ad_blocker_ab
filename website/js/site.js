/* Snip website: the right download for this computer, from the latest release.
 *
 * Without JavaScript, or if GitHub can't be reached, every download link keeps its
 * href: the latest release page (https://github.com/abjoraj-biswas/snip/releases/latest).
 * With it:
 *   1. The visitor's system picks the main button and the highlighted card
 *      (Mac, Windows, or anything else: then the button goes to the Download section).
 *   2. The latest release (GitHub API, kept for an hour in sessionStorage) gives
 *      the real files, their sizes and the version number.
 * Nothing is sent anywhere except the one request to api.github.com.
 */
(() => {
  'use strict';

  const REPO = 'abjoraj-biswas/snip';
  const API = `https://api.github.com/repos/${REPO}/releases/latest`;
  const CACHE_KEY = 'snip-release';
  const CACHE_MS = 60 * 60 * 1000;
  const TIMEOUT_MS = 8000;
  /** data-dl / data-file name -> the release file it stands for */
  const FILES = {
    mac: /^Snip-macOS-v\d+\.\d+\.\d+\.zip$/,
    win: /^Snip-Setup-v\d+\.\d+\.\d+\.exe$/,
    'win-portable': /^Snip-Windows-portable-v\d+\.\d+\.\d+\.zip$/,
    chrome: /^Snip-Chrome-extension-v\d+\.\d+\.\d+\.zip$/,
    sums: /^SHA256SUMS\.txt$/
  };
  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => [...document.querySelectorAll(sel)];

  // ------------------------------------------------------------------ system
  /** 'mac', 'win' or 'other' (Linux, ChromeOS, phones, tablets). */
  function detectSystem(nav = navigator) {
    const ua = nav.userAgent || '';
    const platform = (nav.userAgentData && nav.userAgentData.platform) || nav.platform || '';
    if ((nav.userAgentData && nav.userAgentData.mobile) || /Android|iPhone|iPad|iPod|Mobile|CrOS/i.test(ua)) return 'other';
    if (/Mac/i.test(platform) || /Macintosh/.test(ua)) return nav.maxTouchPoints > 1 ? 'other' : 'mac'; // iPads say "Macintosh"
    if (/Win/i.test(platform) || /Windows/.test(ua)) return 'win';
    return 'other';
  }

  function recommend(system) {
    for (const card of $$('[data-platform]')) {
      const best = card.dataset.platform === system;
      card.classList.toggle('platform-best', best);
      const badge = card.querySelector('.badge[data-best]');
      if (badge) badge.textContent = best ? badge.dataset.best : badge.dataset.other;
      const btn = card.querySelector('.btn');
      btn.classList.toggle('btn-primary', best);
      btn.classList.toggle('btn-outline', !best);
    }
  }

  function applySystem(system) {
    const main = $('#hero-download');
    const other = $('#hero-other');
    if (system === 'win') {
      main.dataset.dl = 'win';
      main.querySelector('span').textContent = 'Download for Windows';
      other.textContent = 'Mac and Chrome';
    } else if (system === 'other') {
      delete main.dataset.dl; // not a download: it goes to the Download section
      main.href = '#download';
      main.querySelector('span').textContent = 'Get Snip';
      other.hidden = true;
      $('#platform-note').hidden = false;
    }
    recommend(system);
  }

  // ------------------------------------------------------------------ release
  const size = (bytes) => (bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`);

  /** The parts of the API's answer the page uses, or null if it isn't a usable release. */
  function parseRelease(json) {
    const version = String((json && json.tag_name) || '').replace(/^v/, '');
    if (!/^\d+\.\d+\.\d+$/.test(version) || !Array.isArray(json.assets)) return null;
    const page = /^https:\/\/github\.com\//.test(json.html_url) ? json.html_url : null;
    const files = {};
    for (const [key, pattern] of Object.entries(FILES)) {
      const a = json.assets.find((x) => x && pattern.test(x.name) && /^https:\/\/github\.com\//.test(x.browser_download_url));
      if (a) files[key] = { name: a.name, size: a.size, url: a.browser_download_url };
    }
    return { version, page, files };
  }

  function readCache() {
    try {
      const c = JSON.parse(sessionStorage.getItem(CACHE_KEY));
      return c && Date.now() - c.at < CACHE_MS ? c.release : null;
    } catch { return null; }
  }
  function writeCache(release) {
    try { sessionStorage.setItem(CACHE_KEY, JSON.stringify({ at: Date.now(), release })); } catch { /* private mode */ }
  }

  async function fetchRelease() {
    const cached = readCache();
    if (cached) return cached;
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
    try {
      const res = await fetch(API, { headers: { Accept: 'application/vnd.github+json' }, signal: ctrl.signal, credentials: 'omit', referrerPolicy: 'no-referrer' });
      if (!res.ok) return null; // 404 (no release yet), 403 (rate limit)…: the fallback links stay
      const release = parseRelease(await res.json());
      if (release) writeCache(release);
      return release;
    } catch {
      return null; // offline, blocked, timed out
    } finally {
      clearTimeout(timer);
    }
  }

  function applyRelease(r) {
    const xy = r.version.split('.').slice(0, 2).join('.');
    $('#hero-version').textContent = r.version;
    const news = $('#news');
    if (news.dataset.for !== xy) {
      // The pill's text is about the version it was written for: link to the new notes instead.
      const a = document.createElement('a');
      a.href = r.page || `https://github.com/${REPO}/releases/latest`;
      a.textContent = `New in ${xy}: see what's new`;
      news.replaceChildren(a);
    }
    if (r.page) for (const a of $$('[data-release]')) a.href = r.page;
    for (const a of $$('[data-dl]')) {
      const f = r.files[a.dataset.dl];
      if (f) a.href = f.url;
    }
    for (const el of $$('[data-file]')) {
      const f = r.files[el.dataset.file];
      el.hidden = !f;
      if (!f) continue;
      el.textContent = el.tagName === 'SPAN' ? ` · ${size(f.size)}` : `${f.name} · ${size(f.size)}`;
    }
  }

  // Exposed for the tests in design/test-website.mjs
  window.snipSite = { detectSystem, parseRelease };

  applySystem(detectSystem());
  fetchRelease().then((r) => { if (r) applyRelease(r); });
})();
