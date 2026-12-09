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
    btn.className = 'remove';
    btn.type = 'button';
    btn.title = `Remove ${domain}`;
    btn.setAttribute('aria-label', `Remove ${domain}`);
    btn.textContent = '×';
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
      a.download = `myadblocker-settings-${new Date().toISOString().slice(0, 10)}.json`;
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
      toast(on ? 'Protection enabled' : 'Protection disabled');
    } catch (err) {
      toast(err.message, true);
    }
  });

  // Highlight the sidebar link for the section in view.
  const links = [...document.querySelectorAll('nav a')];
  const observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        links.forEach((a) => a.classList.toggle('active', a.hash === `#${entry.target.id}`));
      }
    },
    { rootMargin: '-30% 0px -60% 0px' }
  );
  document.querySelectorAll('.panel').forEach((p) => observer.observe(p));
}

wireAddForms();
wireImportExport();
wireMisc();
load().catch((err) => toast(err.message, true));
