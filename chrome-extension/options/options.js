/**
 * Options page: allowlist, custom block domains, import/export, stats.
 * All changes go through the background worker so rules stay in sync.
 */
'use strict';

const $ = (id) => document.getElementById(id);
const fmt = new Intl.NumberFormat();

async function send(type, payload = {}) {
  const res = await chrome.runtime.sendMessage({ type, ...payload });
  if (!res?.ok) throw new Error(res?.error || 'No response from extension');
  return res.result;
}

let toastTimer = null;
function toast(text, isError = false) {
  const el = $('toast');
  el.textContent = text;
  el.classList.toggle('error', isError);
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 2600);
}

/** Render one domain list (allowlist or customBlock). */
function renderList(key, domains) {
  const ul = $(`${key}Items`);
  ul.replaceChildren();
  if (!domains.length) {
    const li = document.createElement('li');
    li.className = 'empty';
    li.textContent = key === 'allowlist' ? 'No paused sites yet' : 'No custom rules yet';
    ul.append(li);
    return;
  }
  for (const domain of domains) {
    const li = document.createElement('li');
    const name = document.createElement('span');
    name.textContent = domain; // textContent: never inject HTML
    const btn = document.createElement('button');
    btn.className = 'btn ghost remove';
    btn.type = 'button';
    btn.setAttribute('aria-label', `Remove ${domain}`);
    btn.textContent = 'Remove';
    btn.addEventListener('click', async () => {
      try {
        await send(key === 'allowlist' ? 'removeAllow' : 'removeCustom', { domain });
        await load();
        toast(`Removed ${domain}`);
      } catch (err) {
        toast(err.message, true);
      }
    });
    li.append(name, btn);
    ul.append(li);
  }
}

async function load() {
  const s = await send('getSettings');
  renderList('allowlist', s.allowlist);
  renderList('customBlock', s.customBlock);
  $('totalCount').textContent = fmt.format(s.totalBlocked);
  $('powerSwitch').setAttribute('aria-checked', String(s.enabled));
}

function wireAddForms() {
  document.querySelectorAll('form.add-row').forEach((form) => {
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const input = form.querySelector('input');
      const value = input.value.trim();
      if (!value) return;
      const type = form.dataset.list === 'allowlist' ? 'addAllow' : 'addCustom';
      try {
        const domain = await send(type, { domain: value });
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
      const data = await send('exportSettings');
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `snip-settings-${new Date().toISOString().slice(0, 10)}.json`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      toast('Settings exported');
    } catch (err) {
      toast(err.message, true);
    }
  });

  $('importFile').addEventListener('change', async (e) => {
    const file = e.target.files[0];
    e.target.value = ''; // allow importing the same file twice
    if (!file) return;
    try {
      // Also accepts myadblocker-settings-*.json files exported before the rename.
      const data = JSON.parse(await file.text());
      const result = await send('importSettings', { data });
      await load();
      toast(`Imported ${result.allowlist.length} allowed and ${result.customBlock.length} blocked domains`);
    } catch (err) {
      toast(`Import failed: ${err.message}`, true);
    }
  });
}

function wireMisc() {
  $('resetStats').addEventListener('click', async () => {
    if (!confirm('Reset the all-time blocked counter to 0?')) return;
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
 * One section at a time. The URL hash (#allowlist, #custom, #stats, #backup)
 * says which; the panels' ids are "panel-…", so the hash never matches an
 * element and the browser never scrolls. Clicking a tab link sets the hash,
 * and `hashchange` (clicks, back/forward, edited URL) shows the section. */
const TABS = ['allowlist', 'custom', 'stats', 'backup'];

function tabFromHash() {
  const key = decodeURIComponent(location.hash.slice(1)).toLowerCase();
  return TABS.includes(key) ? key : TABS[0];
}

function showTab(key) {
  for (const k of TABS) {
    const on = k === key;
    const tab = $(`tab-${k}`);
    tab.setAttribute('aria-selected', String(on));
    tab.classList.toggle('active', on);
    tab.tabIndex = on ? 0 : -1;
    $(`panel-${k}`).hidden = !on;
    document.querySelector(`.page-head [data-desc="${k}"]`).hidden = !on;
  }
  const name = $(`tab-${key}`).textContent.trim();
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

wireTabs();
wireAddForms();
wireImportExport();
wireMisc();
load().catch((err) => toast(err.message, true));
