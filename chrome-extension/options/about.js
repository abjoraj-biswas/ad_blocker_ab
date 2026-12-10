/**
 * The About tab: version, updates, release notes, and moving Snip to its
 * permanent folder. The work is done by updates.js in the background worker;
 * this page only asks it how things are going.
 */
import { formatDate, parseDate } from '../lib/stats.js';

const $ = (id) => document.getElementById(id);
const POLL_MS = 400;

let send;
let toast;
let timer = null;
let moving = false; // "Get ready" worked: show the next steps

/** "just now", "5 min ago", "3 h ago", "9 Dec". */
export function ago(ms, now = Date.now()) {
  const min = Math.floor((now - ms) / 60_000);
  if (!parseDate(ms)) return 'never';
  if (min < 1) return 'just now';
  if (min < 60) return `${min} min ago`;
  return min < 24 * 60 ? `${Math.floor(min / 60)} h ago` : formatDate(ms);
}

function render(s) {
  const busy = !!s.running;
  $('updateBanner').hidden = !s.offered || busy;
  $('updateBannerText').textContent = s.offered ? `Snip ${s.offered} is available` : '';
  $('aboutDot').hidden = !s.available;

  $('versionText').textContent = `Snip ${s.version}`;
  const status = s.checking ? 'Checking…' : s.available ? `Snip ${s.available} is available.`
    : s.checkedAt ? 'You have the newest version.' : '';
  $('checkText').textContent = `${status} Last checked: ${ago(s.checkedAt)}.`.trim();
  $('checkBtn').disabled = busy || s.checking;
  $('autoCheck').checked = s.auto;

  $('updateNow').hidden = !s.available;
  $('updateNow').disabled = busy;
  $('updateNow').textContent = s.available ? `Update to ${s.available}` : '';
  $('updateProgress').hidden = !busy;
  $('updateStep').textContent = s.running?.step || '';
  $('updateBar').value = s.running?.progress || 0;

  $('updateNote').hidden = !s.note;
  $('updateNoteText').textContent = s.note;
  $('updateProblem').hidden = !s.problem;
  $('updateProblem').textContent = s.problem?.text || '';

  $('manualCard').hidden = !s.problem?.manual;
  $('releaseLink').href = s.page;
  $('zipName').textContent = `Snip-Chrome-extension-v${s.available || s.version}.zip`;
  $('moveCard').hidden = s.installed;
  $('moveSteps').hidden = !moving;

  $('notesCard').hidden = !s.release?.notes;
  $('notesTitle').textContent = s.release ? `What's new in ${s.release.version}` : '';
  $('notesText').textContent = s.release?.notes || ''; // plain text, never HTML
}

/** Show the state, and keep following it while something is going on. */
export async function refreshAbout() {
  clearTimeout(timer);
  let s;
  try {
    s = await send('getUpdateState');
  } catch {
    return; // an old background worker: the page shows "press reload" already
  }
  if (!s?.version) return;
  render(s);
  if (s.running || s.checking) timer = setTimeout(refreshAbout, POLL_MS);
}

/** A button that asks the worker for something; problems end up in the toast. */
function onClick(id, job) {
  $(id).addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      await job();
    } catch (err) {
      toast(err.message, true);
    } finally {
      btn.disabled = false;
      await refreshAbout();
    }
  });
}

/** Save `data` as a file in the downloads folder. */
export function saveFile(data, name) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = `${name}-${new Date().toISOString().slice(0, 10)}.json`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function wireAbout(tools) {
  ({ send, toast } = tools);
  onClick('checkBtn', async () => {
    const check = send('checkForUpdate');
    check.catch(() => {}); // it may fail while the next line runs; handled below
    await refreshAbout();
    await check;
  });
  $('autoCheck').addEventListener('change', (e) =>
    send('setAutoCheck', { on: e.target.checked }).catch((err) => toast(err.message, true)));
  const update = async () => {
    location.hash = 'about';
    await send('updateNow');
  };
  onClick('updateNow', update);
  onClick('bannerUpdate', update);
  onClick('bannerLater', () => send('updateLater'));
  onClick('noteClose', () => send('dismissNote'));

  onClick('moveBtn', async () => {
    const r = await send('prepareMove');
    moving = !r.noApp;
    $('moveNoApp').hidden = !r.noApp;
    $('moveNoAppText').textContent = r.noApp || '';
    $('movePath').textContent = r.path || '';
    if (moving) toast('Your data is saved and the folder is ready');
  });
  const saveData = async () => {
    saveFile(await send('exportData'), 'snip-data');
    toast('Your data was saved to a file');
  };
  onClick('moveFile', saveData);
  onClick('manualFile', saveData);
  onClick('copyPath', async () => {
    await navigator.clipboard.writeText($('movePath').textContent);
    toast('Copied');
  });
  // Links to chrome:// pages only work through the tabs API.
  document.querySelectorAll('.open-extensions').forEach((b) =>
    b.addEventListener('click', () => chrome.tabs.create({ url: 'chrome://extensions' })));
}
