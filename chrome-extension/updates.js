/**
 * updates.js: new versions of the extension, and keeping its data safe.
 *
 *  - Once a day (and with "Check for updates") it asks the GitHub API for the
 *    newest release. That is the only network request Snip makes.
 *  - Chrome doesn't let an extension change its own files, so "Update now" asks
 *    the Snip desktop app to do it (native messaging): back up the data,
 *    download, check the SHA-256, replace the files. Then Snip reloads itself.
 *    Without the app, the About tab shows the steps to do it by hand.
 *  - After a reload the data is compared with the backup, and anything missing
 *    is put back. A brand new copy takes over a backup nobody has used yet.
 *
 * In chrome.storage.local:
 *    installId        this copy (see lib/transfer.js)
 *    update           what the last check found
 *    updateLater      the version "Later" was chosen for
 *    autoUpdateCheck  false: only check when asked
 *    pendingCheck     compare the data with a backup: { id, reason, from (version),
 *                     keys (what was stored), missing (of those), statsReset, reopen }
 *    newCopy          { at }: installed just now, look for a backup to take over
 *    updateNote       shown once on the About tab
 */
import { closeBatches, connectHost, editQueue, NoApp } from './desktop-bridge.js';
import { blockedUntil, DAY_MS, isNewer, LATEST_URL, parseRelease, RELEASES_PAGE, releasePage } from './lib/release.js';
import { findLoss, isBackup, makeBackup, mergeBackup } from './lib/transfer.js';

const ALARM = 'update-check';
const MARK = 'snip-installed.json'; // written by the app into the permanent folder
const PART_BYTES = 450_000;         // one part of a backup per message
const NEW_COPY_MS = 60_000;
const TIMEOUT_MS = 30_000;
const VERSION = chrome.runtime.getManifest().version;

let queueStats; // background.js: one change of the counters after the other
let flushStats;
let syncRules;

const local = chrome.storage.local;
const errorText = (err) => err?.message || String(err);

// ---------------------------------------------------------------------------
// Checking
// ---------------------------------------------------------------------------

let checking = null;

/** Ask GitHub. `asked`: the user wants it now, so a problem is an error. */
function checkForUpdate(asked) {
  checking ||= askGitHub().finally(() => { checking = null; });
  return checking.then(async () => {
    if (asked) await local.remove('updateLater');
    await showDot();
  }, async (err) => {
    await showDot();
    if (asked) throw err;
  });
}

async function askGitHub() {
  const { update = {} } = await local.get('update');
  const now = Date.now();
  const wait = (until) => `GitHub allows only a limited number of checks. Try again in about ${
    Math.max(1, Math.round((until - now) / 60_000))} min.`;
  if (update.blockedUntil > now && update.blockedUntil <= now + DAY_MS) throw new Error(wait(update.blockedUntil));
  const next = { ...update, triedAt: now };
  delete next.blockedUntil;
  // First of all: whatever happens next, there is only one automatic try a day.
  await local.set({ update: next });
  let res;
  let body;
  try {
    res = await fetch(LATEST_URL, {
      headers: { Accept: 'application/vnd.github+json', ...(update.etag && { 'If-None-Match': update.etag }) },
      credentials: 'omit', cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(TIMEOUT_MS)
    });
    if (res.status === 200) body = await res.text();
  } catch {
    throw new Error('Couldn\'t reach GitHub. Check your internet connection and try again.');
  }
  if (res.status === 403 || res.status === 429) {
    next.blockedUntil = blockedUntil((name) => res.headers.get(name), now);
    await local.set({ update: next });
    throw new Error(wait(next.blockedUntil));
  }
  if (res.status === 404) Object.assign(next, { etag: null, release: null }); // nothing published yet
  else if (res.status === 200) {
    let data;
    try {
      data = JSON.parse(body);
    } catch {
      throw new Error('GitHub\'s answer couldn\'t be read. Try again later.');
    }
    Object.assign(next, { etag: res.headers.get('ETag'), release: parseRelease(data) });
  } else if (res.status !== 304) throw new Error(`GitHub couldn't answer (error ${res.status}). Try again later.`);
  next.checkedAt = now;
  await local.set({ update: next });
}

async function checkIfDue() {
  const { update, autoUpdateCheck } = await local.get(['update', 'autoUpdateCheck']);
  const age = Date.now() - (update?.triedAt || 0);
  if (autoUpdateCheck !== false && !(age >= 0 && age < DAY_MS)) await checkForUpdate(false);
}

/** The newer version, or null. */
function available({ update }) {
  const r = update?.release;
  return r && isNewer(r.version, VERSION) ? r : null;
}

/** What the banners offer: not after "Later". */
export async function offeredVersion() {
  const s = await local.get(['update', 'updateLater']);
  const r = available(s);
  return r && r.version !== s.updateLater ? r.version : null;
}

/** A dot on the toolbar icon. Not the badge: that shows the number of blocked ads. */
async function showDot() {
  const { action } = chrome.runtime.getManifest();
  const version = await offeredVersion();
  try {
    if (!version) {
      await chrome.action.setIcon({ path: Object.fromEntries(Object.entries(action.default_icon).map(([k, f]) => [k, `/${f}`])) });
      await chrome.action.setTitle({ title: action.default_title });
      return;
    }
    const imageData = {};
    for (const size of [16, 32]) {
      const ctx = new OffscreenCanvas(size, size).getContext('2d');
      const file = await fetch(chrome.runtime.getURL(action.default_icon[size]));
      ctx.drawImage(await createImageBitmap(await file.blob()), 0, 0, size, size);
      const circle = (radius, color) => {
        ctx.beginPath();
        ctx.arc(size * 0.79, size * 0.21, size * radius, 0, 2 * Math.PI);
        ctx.fillStyle = color;
        ctx.fill();
      };
      circle(0.21, '#ffffff');
      circle(0.15, '#1a73e8');
      imageData[size] = ctx.getImageData(0, 0, size, size);
    }
    await chrome.action.setIcon({ imageData });
    await chrome.action.setTitle({ title: `Snip ${version} is available` });
  } catch (err) {
    console.warn('Update dot:', err);
  }
}

// ---------------------------------------------------------------------------
// Backups
// ---------------------------------------------------------------------------

const toBase64 = (bytes) => {
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
};

/** Everything in storage, with nothing left in memory. */
async function currentBackup(reason) {
  await started;
  await flushStats();
  await closeBatches();
  return makeBackup(await local.get(null), { reason, extensionVersion: VERSION });
}

/** Save a backup in the app's data folder. Returns its id. */
async function putBackup(host, reason) {
  const bytes = new TextEncoder().encode(JSON.stringify(await currentBackup(reason)));
  const hash = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
  const sha256 = [...hash].map((b) => b.toString(16).padStart(2, '0')).join('');
  const id = crypto.randomUUID();
  const parts = Math.max(1, Math.ceil(bytes.length / PART_BYTES));
  let reply;
  for (let part = 0; part < parts; part++) {
    const data = toBase64(bytes.subarray(part * PART_BYTES, (part + 1) * PART_BYTES));
    reply = await host.ask({ type: 'backup_put', id, part, parts, sha256, data });
  }
  if (!reply.saved) throw new Error('Your data couldn\'t be backed up, so nothing was changed.');
  return id;
}

/** { id, backup }, or null. Without `id`: the newest one nobody has used yet. */
async function getBackup(host, id) {
  const chunks = [];
  let parts = 1;
  for (let part = 0; part < parts; part++) {
    const r = await host.ask({ type: 'backup_get', part, ...(id && { id }) });
    if (!r.found) return null;
    ({ id, parts } = r);
    chunks.push(Uint8Array.from(atob(r.data), (c) => c.charCodeAt(0)));
  }
  const backup = JSON.parse(await new Blob(chunks).text());
  return isBackup(backup) ? { id, backup } : null;
}

/** Change the stored data in one step: `plan(current)` says what to set. */
function changeData(plan) {
  return queueStats(async () => {
    let changed = false;
    await editQueue(async (desktopQueue) => {
      const current = await local.get(null);
      const { desktopQueue: queue = desktopQueue, ...set } = plan({ ...current, desktopQueue });
      changed = Object.keys(set).length > 0;
      if (changed) await local.set(set);
      return queue;
    });
    return changed;
  }).then(async (changed) => {
    if (changed) await syncRules();
    return changed;
  });
}

// ---------------------------------------------------------------------------
// After a start
// ---------------------------------------------------------------------------

/** Runs before anything else touches the storage (see startUpdates). */
async function noteStart() {
  const stored = await local.get(null);
  const set = {};
  if (!stored.installId) {
    set.installId = crypto.randomUUID();
    if (!('enabled' in stored) && !('totalBlocked' in stored)) set.newCopy = { at: Date.now() };
  }
  let reopen = false;
  if (stored.pendingCheck) {
    // Remember what is missing now, before the defaults are filled in.
    const { keys = [], missing = [], reopen: again, ...rest } = stored.pendingCheck;
    reopen = !!again;
    set.pendingCheck = { ...rest, keys, missing: [...new Set([...missing, ...keys.filter((k) => !(k in stored))])] };
  }
  if (Object.keys(set).length) await local.set(set);
  return reopen;
}

const openAbout = () => chrome.tabs.create({ url: chrome.runtime.getURL('options/options.html#about') }).catch(() => {});

let settling = false;

/** Compare the data with the backup, or take one over. Tried again if the app doesn't answer. */
async function settle() {
  if (settling || running) return;
  settling = true;
  let host;
  try {
    const { pendingCheck, newCopy } = await local.get(['pendingCheck', 'newCopy']);
    if (!pendingCheck && !newCopy) return;
    if (newCopy && Date.now() - newCopy.at > DAY_MS) {
      await local.remove('newCopy');
      return;
    }
    host = connectHost();
    if (newCopy) await takeOver(host, newCopy);
    else await checkData(host, pendingCheck);
  } catch (err) {
    if (!(err instanceof NoApp)) console.warn('Data check:', err);
  } finally {
    host?.close();
    settling = false;
  }
}

async function takeOver(host, newCopy) {
  const found = await getBackup(host);
  if (found) {
    const fresh = Date.now() - newCopy.at < NEW_COPY_MS;
    await changeData((current) => mergeBackup(current, found.backup, { fresh }));
    await local.set({ updateNote: 'Your lists, settings and statistics were moved to this copy of Snip.' });
    await local.remove('newCopy'); // before claiming: reading a backup twice is harmless, losing it isn't
    await host.ask({ type: 'backup_claim', id: found.id });
  } else await local.remove('newCopy');
}

async function checkData(host, pending) {
  // Moving: the backup must stay available until Snip really runs from the new folder.
  if (pending.reason === 'move' && !await ownToken()) return;
  const found = await getBackup(host, pending.id);
  let restored = false;
  if (found) {
    const { pendingCheck: now } = await local.get('pendingCheck');
    restored = await changeData((current) => {
      for (const key of now?.missing || []) delete current[key];
      return findLoss(current, found.backup, { statsReset: !!now?.statsReset });
    });
  }
  const done = pending.reason === 'move' ? 'Snip now runs from its permanent folder.'
    : VERSION === pending.from ? '' : `Updated to ${VERSION}.`;
  const data = !found ? '' : restored ? 'Some data was missing and was put back from the backup.' : 'Your lists, settings and statistics were kept.';
  await local.set({ updateNote: done && `${done} ${data}`.trim() });
  await local.remove('pendingCheck');
  if (pending.reason === 'move') openAbout(); // Chrome closed Snip's pages
  if (found) await host.ask({ type: 'backup_claim', id: found.id });
}

/** "Reset stats" while a check is waiting: don't bring the old counts back. */
export async function noteStatsReset() {
  const { pendingCheck } = await local.get('pendingCheck');
  if (pendingCheck) await local.set({ pendingCheck: { ...pendingCheck, statsReset: true } });
}

// ---------------------------------------------------------------------------
// Updating and moving
// ---------------------------------------------------------------------------

/** The mark of the permanent folder, if Snip runs from there. */
async function ownToken() {
  try {
    return (await (await fetch(chrome.runtime.getURL(MARK))).json()).token || null;
  } catch {
    return null;
  }
}

let running = null;  // { step, progress } while updating
let problem = null;  // { text, manual } of the last try

const planCheck = async (id, reason) => local.set({
  pendingCheck: { id, reason, from: VERSION, keys: Object.keys(makeBackup(await local.get(null), { reason }).storage) }
});

/** Runs until Snip reloads itself, or sets `problem`. */
async function updateNow() {
  if (running) return;
  running = { step: 'Getting ready…', progress: 0 };
  problem = null;
  let host;
  try {
    const release = available(await local.get('update'));
    if (!release) throw new Error('Snip is up to date.');
    if (!release.hasZip) throw new Error(`Snip ${release.version} is out, but this release has no download for Chrome.`);
    host = connectHost();
    const { extension } = await host.ask({ type: 'extension_info' });
    const token = await ownToken();
    if (!token || token !== extension.token) {
      throw new Error('Snip can only update the copy in its permanent folder. Move it there first: the steps are below.');
    }
    running.step = 'Saving your data…';
    await planCheck(await putBackup(host, 'update'), 'update');
    running.step = `Downloading Snip ${release.version}…`;
    const done = await host.ask({ type: 'extension_update', version: release.version }, (p) => { running.progress = p; });
    if (done.extension.version !== release.version) throw new Error('The files weren\'t replaced. Try again.');
    // Extension pages close when Snip reloads: open the About tab again afterwards.
    const { pendingCheck } = await local.get('pendingCheck');
    await local.set({ pendingCheck: { ...pendingCheck, reopen: true } });
    await flushStats();
    await closeBatches();
    chrome.runtime.reload();
  } catch (err) {
    await local.remove('pendingCheck');
    if (err instanceof NoApp) {
      problem = { text: `${err.message} So this update has to be done by hand: the steps are below.`, manual: true };
      const { update } = await local.get('update');
      chrome.tabs.create({ url: releasePage(update?.release?.version) }).catch(() => {});
    } else problem = { text: errorText(err), manual: false };
    running = null;
  } finally {
    host?.close();
  }
}

/** Save the data and let the app put a copy in the permanent folder. */
async function prepareMove() {
  if (running) throw new Error('Snip is busy. Try again in a moment.');
  const host = connectHost();
  try {
    const { extension } = await host.ask({ type: 'extension_install', version: VERSION });
    await planCheck(await putBackup(host, 'move'), 'move');
    await host.ask({ type: 'extension_show' }).catch(() => {});
    return { path: extension.path };
  } catch (err) {
    if (err instanceof NoApp) return { noApp: err.message };
    throw err;
  } finally {
    host.close();
  }
}

/** Messages from Snip's own pages. background.js refuses them from anywhere else. */
export const updateHandlers = {
  async getUpdateState() {
    const s = await local.get(['update', 'autoUpdateCheck', 'updateNote']);
    const release = s.update?.release || null;
    return {
      version: VERSION,
      auto: s.autoUpdateCheck !== false,
      checking: !!checking,
      checkedAt: s.update?.checkedAt || null,
      release: release && { version: release.version, notes: release.notes },
      available: available(s)?.version || null,
      offered: await offeredVersion(),
      page: release ? releasePage(release.version) : RELEASES_PAGE,
      installed: !!await ownToken(),
      note: s.updateNote || '',
      running,
      problem
    };
  },
  async checkForUpdate() {
    problem = null;
    await checkForUpdate(true);
    return {};
  },
  async setAutoCheck({ on }) {
    await local.set({ autoUpdateCheck: !!on });
    return {};
  },
  async updateLater() {
    const r = available(await local.get('update'));
    if (r) await local.set({ updateLater: r.version });
    await showDot();
    return {};
  },
  async dismissNote() {
    await local.remove('updateNote');
    return {};
  },
  async updateNow() {
    updateNow(); // the About tab follows it with getUpdateState
    return {};
  },
  prepareMove,
  async exportData() {
    return currentBackup('file');
  },
  /** A file from exportData, or a backup from the app's data folder. */
  async importData({ data }) {
    await started;
    const backup = isBackup(data?.content) ? data.content : data;
    const { newCopy } = await local.get('newCopy');
    await changeData((current) => mergeBackup(current, backup, { fresh: !!newCopy }));
    await local.remove('newCopy');
    const { allowlist, customBlock } = await local.get(['allowlist', 'customBlock']);
    return { allowlist, customBlock };
  }
};

// ---------------------------------------------------------------------------

let started = Promise.resolve();

/** Call this first when the worker starts: nothing may touch the storage before. */
export function startUpdates(tools) {
  ({ queueStats, flushStats, syncRules } = tools);
  started = queueStats(noteStart);
  chrome.alarms.onAlarm.addListener((a) => {
    if (a.name === ALARM) checkIfDue();
    else settle(); // the bridge's alarm, once a minute
  });
  chrome.alarms.get(ALARM).then((a) => a || chrome.alarms.create(ALARM, { periodInMinutes: 60 }));
  started.then(async (reopen) => {
    await settle();
    if (reopen) openAbout();
    await showDot();
    await checkIfDue();
  }).catch((err) => console.warn('Updates:', err));
}
