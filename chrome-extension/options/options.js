/**
 * Options page: allowlist, custom block domains, import/export, stats, about.
 * All changes go through the background worker so rules stay in sync.
 */
import { fitNumbers, watchNumbers } from '../lib/fit.js';
import { refreshAbout, saveFile, wireAbout } from './about.js';
import { setHistory, wireChart } from './chart.js';
import { BACKUP_KIND } from '../lib/transfer.js';
import { cleanHistory, formatCount, formatDate, KEEP_DAYS, localDay } from '../lib/stats.js';

const $ = (id) => document.getElementById(id);

async function send(type, payload = {}) {
  const res = await chrome.runtime.sendMessage({ type, ...payload });
  if (!res?.ok) throw new Error(res?.error || 'No response from extension');
  return res.result;
}

let toastTimer = null;
function toast(text, isError = false) {
  const box = $('toast');
  box.textContent = text;
  box.classList.toggle('error', isError);
  box.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.classList.remove('show'), 2600);
}

const LISTS = {
  allowlist: { remove: 'removeAllow', add: 'addAllow', dated: 'Paused since', empty: 'No paused sites yet' },
  customBlock: { remove: 'removeCustom', add: 'addCustom', dated: 'Added', empty: 'No custom rules yet' }
};

function el(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text; // textContent: never inject HTML
  return node;
}

/** Render one domain list (allowlist or customBlock), newest first. */
function renderList(key, domains, dates) {
  const count = $(`${key}Count`);
  count.textContent = formatCount(domains.length);
  count.hidden = !domains.length;

  const ul = $(`${key}Items`);
  const content = JSON.stringify([domains, dates]);
  if (ul.dataset.content === content) return; // unchanged: keep the keyboard focus
  ul.dataset.content = content;

  // Domains without a date (added before v1.1.3) come last, A to Z.
  const sorted = [...domains].sort((a, b) =>
    (dates[b] || '').localeCompare(dates[a] || '') || a.localeCompare(b));
  ul.replaceChildren(...sorted.map((domain) => {
    const li = el('li', '');
    const letter = el('span', 'letter', domain[0]);
    letter.setAttribute('aria-hidden', 'true');
    const info = el('div', 'domain');
    info.append(el('div', 'domain-name', domain));
    const date = formatDate(dates[domain]);
    if (date) info.append(el('div', 'domain-date', `${LISTS[key].dated} ${date}`));
    const btn = el('button', 'btn ghost remove', 'Remove');
    btn.type = 'button';
    btn.setAttribute('aria-label', `Remove ${domain}`);
    btn.addEventListener('click', () => removeDomain(key, domain, btn));
    li.append(letter, info, btn);
    return li;
  }));
  if (!domains.length) ul.append(el('li', 'empty', LISTS[key].empty));
}

async function removeDomain(key, domain, btn) {
  const index = [...$(`${key}Items`).querySelectorAll('.remove')].indexOf(btn);
  try {
    await send(LISTS[key].remove, { domain });
    await load();
    // Keep the keyboard focus in the list: the next row, or the input if it's empty.
    const left = $(`${key}Items`).querySelectorAll('.remove');
    (left[Math.min(index, left.length - 1)] || document.querySelector(`form[data-list="${key}"] input`)).focus();
    toast(`Removed ${domain}`);
  } catch (err) {
    toast(err.message, true);
  }
}

async function load() {
  const s = await send('getSettings');
  // Anything may be missing: after an update Chrome shows this new page while
  // the old background worker keeps running until the extension is reloaded.
  renderList('allowlist', s.allowlist || [], s.allowlistDates || {});
  renderList('customBlock', s.customBlock || [], s.customBlockDates || {});

  $('totalCount').textContent = formatCount(s.totalBlocked);
  const since = formatDate(s.firstUse, true);
  $('sinceText').textContent = since && ` since ${since}`;
  $('pageCount').textContent = formatCount(s.pageBlocked);
  $('pageHost').textContent = s.pageHost || '';
  $('pageHost').title = s.pageHost || '';
  $('todayCount').textContent = formatCount(s.blockedToday);
  $('youtubeCount').textContent = formatCount(s.youtubeBlocked);
  fitNumbers();

  $('protection').dataset.state = s.enabled ? 'on' : 'off';
  $('powerSwitch').setAttribute('aria-checked', String(s.enabled));
  $('powerStatus').textContent = s.enabled ? 'Protected' : 'Protection off';
  $('powerHint').textContent = s.enabled ? 'Click to turn off' : 'Click to turn on';

  const h = await send('getHistory', { days: KEEP_DAYS }).catch(() => null);
  $('reloadNote').hidden = !!h; // only an old background worker doesn't know getHistory
  setHistory({ history: cleanHistory(h?.history), today: h?.today || localDay() });
}

function wireAddForms() {
  document.querySelectorAll('form.add-bar').forEach((form) => {
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const input = form.querySelector('input');
      const value = input.value.trim();
      if (!value) return;
      try {
        const domain = await send(LISTS[form.dataset.list].add, { domain: value });
        input.value = '';
        await load();
        toast(`Added ${domain}`);
      } catch (err) {
        toast(err.message, true);
      }
    });
  });
}

function wireImportExport() {
  $('exportBtn').addEventListener('click', async () => {
    try {
      saveFile(await send('exportSettings'), 'snip-settings');
      toast('Settings exported');
    } catch (err) {
      toast(err.message, true);
    }
  });

  $('importBtn').addEventListener('click', () => $('importFile').click());
  $('importFile').addEventListener('change', async (e) => {
    const file = e.target.files[0];
    e.target.value = ''; // allow importing the same file twice
    if (!file) return;
    try {
      // Also accepts myadblocker-settings-*.json files exported before the rename.
      const data = JSON.parse(await file.text());
      // A data file (About → Moving Snip) has everything, and is added to what is here.
      const full = [data?.kind, data?.content?.kind].includes(BACKUP_KIND);
      const result = await send(full ? 'importData' : 'importSettings', { data });
      await load();
      toast(full ? 'Your lists and statistics were added' : `Imported ${result.allowlist.length} allowed and ${result.customBlock.length} blocked domains`);
    } catch (err) {
      toast(`Import failed: ${err.message}`, true);
    }
  });
}

function wireMisc() {
  $('resetStats').addEventListener('click', async () => {
    if (!confirm('Reset all blocked counters to 0 and clear the chart history? This can\'t be undone.')) return;
    try {
      await send('resetStats');
      await load();
      toast('Stats reset');
    } catch (err) {
      toast(err.message, true);
    }
  });

  $('powerSwitch').addEventListener('click', async () => {
    const on = $('powerSwitch').getAttribute('aria-checked') !== 'true';
    try {
      await send('setEnabled', { enabled: on });
      await load();
      toast(on ? 'Protection on' : 'Protection off');
    } catch (err) {
      toast(err.message, true);
    }
  });
}

/* Sidebar tabs --------------------------------------------------------------
 * One section at a time. The URL hash (#allowlist, #custom, #stats, #backup,
 * #about) says which; the panels' ids are "panel-…", so the hash never matches an
 * element and the browser never scrolls. Clicking a tab link sets the hash,
 * and `hashchange` (clicks, back/forward, edited URL) shows the section. */
const TABS = ['allowlist', 'custom', 'stats', 'backup', 'about'];

function tabFromHash() {
  const key = decodeURIComponent(location.hash.slice(1)).toLowerCase();
  return TABS.includes(key) ? key : TABS[0];
}

function showTab(key) {
  for (const k of TABS) {
    const on = k === key;
    const tab = $(`tab-${k}`);
    tab.setAttribute('aria-selected', String(on));
    tab.tabIndex = on ? 0 : -1;
    $(`panel-${k}`).hidden = !on;
    document.querySelector(`.page-head [data-desc="${k}"]`).hidden = !on;
  }
  const name = $(`tab-${key}`).querySelector('.tab-name').textContent;
  $('pageTitle').textContent = name;
  document.title = `Snip · ${name}`;
}

function wireTabs() {
  const tabs = TABS.map((k) => $(`tab-${k}`));
  document.querySelector('nav[role="tablist"]').addEventListener('keydown', (e) => {
    const i = tabs.indexOf(document.activeElement);
    if (i < 0) return;
    let next = null;
    if (e.key === 'ArrowDown' || e.key === 'ArrowRight') next = (i + 1) % tabs.length;
    else if (e.key === 'ArrowUp' || e.key === 'ArrowLeft') next = (i - 1 + tabs.length) % tabs.length;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = tabs.length - 1;
    else if (e.key === ' ' || e.key === 'Spacebar') {
      e.preventDefault(); // don't scroll; open it like Enter does
      tabs[i].click();
      return;
    }
    if (next === null) return;
    e.preventDefault();
    tabs.forEach((t, j) => { t.tabIndex = j === next ? 0 : -1; });
    tabs[next].focus();
  });
  // Show the tab at once on click; the link then sets the hash (a history
  // entry), and hashchange covers back/forward and edited URLs.
  tabs.forEach((t, j) => t.addEventListener('click', () => showTab(TABS[j])));
  window.addEventListener('hashchange', () => showTab(tabFromHash()));
  showTab(tabFromHash());
}

watchNumbers('.total-num', '.stats-row .stat-num');
wireChart();
wireTabs();
wireAddForms();
wireImportExport();
wireMisc();
wireAbout({ send, toast });
refreshAbout();
load().catch((err) => toast(err.message, true));
// Coming back to this tab: show what changed meanwhile (counters, popup changes).
document.addEventListener('visibilitychange', () => {
  if (document.hidden) return;
  load().catch(() => {});
  refreshAbout();
});
