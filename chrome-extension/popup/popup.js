/**
 * Popup logic: reads state from the background worker, renders it, and
 * sends toggle / pause commands back.
 */
import { fitNumbers, watchNumbers } from '../lib/fit.js';

const $ = (id) => document.getElementById(id);
const fmt = new Intl.NumberFormat();

let tab = null; // the active tab when the popup opened
let state = null; // last state from the background worker

/** Send a message to the background worker; throws on error. */
async function send(type, payload = {}) {
  const res = await chrome.runtime.sendMessage({ type, ...payload });
  if (!res?.ok) throw new Error(res?.error || 'No response from extension');
  return res.result;
}

function showHint(text, isError = false) {
  const hint = $('hint');
  hint.textContent = text;
  hint.classList.toggle('error', isError);
  hint.hidden = !text;
}

function render() {
  const app = $('app');
  const { enabled, paused, host, pageBlocked, totalBlocked } = state;

  app.dataset.state = !enabled ? 'off' : paused ? 'paused' : 'on';
  $('powerSwitch').setAttribute('aria-checked', String(enabled));
  const status = $('statusText');
  status.textContent = !enabled ? 'Protection off' : paused ? 'Paused here' : 'Protected';
  status.classList.toggle('is-on', enabled && !paused);

  $('hostName').textContent = host || 'No website';
  $('hostName').title = host || '';

  const pauseBtn = $('pauseBtn');
  pauseBtn.disabled = !host || !enabled;
  pauseBtn.textContent = paused ? 'Resume blocking' : 'Pause on this site';
  pauseBtn.classList.toggle('primary', paused);

  $('updateBanner').hidden = !state.update;
  $('updateText').textContent = state.update ? `Snip ${state.update} is available` : '';

  $('pageCount').textContent = fmt.format(pageBlocked);
  $('totalCount').textContent = fmt.format(totalBlocked);
  fitNumbers();
}

async function refresh() {
  state = await send('getPopupState', { tabId: tab?.id, url: tab?.url || '' });
  render();
}

async function init() {
  [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  try {
    await refresh();
  } catch (err) {
    showHint(err.message, true);
  }

  $('powerSwitch').addEventListener('click', async () => {
    try {
      await send('setEnabled', { enabled: !state.enabled });
      await refresh();
      showHint('Reload the page to apply the change');
    } catch (err) {
      showHint(err.message, true);
    }
  });

  $('pauseBtn').addEventListener('click', async () => {
    try {
      await send('setSitePaused', { url: tab.url, paused: !state.paused });
      // Reload so the new allow/block rules apply to the whole page.
      await chrome.tabs.reload(tab.id);
      await refresh();
      showHint('');
    } catch (err) {
      showHint(err.message, true);
    }
  });

  /** Open the options page on one of its tabs, then close the popup. */
  const openOptions = (hash) => async (e) => {
    e.preventDefault();
    try {
      await chrome.tabs.create({ url: chrome.runtime.getURL(`options/options.html#${hash}`) });
    } catch {
      chrome.runtime.openOptionsPage();
    }
    window.close();
  };
  $('statsLink').addEventListener('click', openOptions('stats'));
  $('updateBanner').addEventListener('click', openOptions('about')); // notes, "Update now" and progress
  $('openOptions').addEventListener('click', openOptions('allowlist'));
  $('optionsLink').addEventListener('click', openOptions('allowlist'));

  // Live-update the page counter while the popup is open.
  setInterval(() => refresh().catch(() => {}), 1500);
}

watchNumbers('.stats-card .stat-num');
init();
