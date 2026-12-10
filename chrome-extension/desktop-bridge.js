/**
 * desktop-bridge.js: sends blocked-request counts to the Snip desktop
 * app on THIS computer, so its lifetime statistics include Chrome.
 *
 * Uses Chrome's native messaging (host "com.snip.stats"), which only
 * talks to a program installed on this computer. Nothing goes over the
 * network. If the desktop app isn't installed, counts wait in
 * chrome.storage.local (up to 30 days) and are sent once it is.
 *
 * Delivery is safe to retry: every batch gets an id before it's sent, and
 * the app ignores an id it has already recorded, so nothing is counted twice.
 *
 * connectHost() is the same connection for longer talks: backups and updates
 * of the extension (updates.js).
 */

const HOST = 'com.snip.stats';
const QUEUE_KEY = 'desktopQueue';
const MAX_AGE_HOURS = 24 * 30; // drop counts the app hasn't collected after 30 days
const MAX_DOMAINS_PER_BATCH = 5000;
const SEND_DELAY_MS = 15_000;
const ALARM = 'desktop-bridge';
const ANSWER_MS = 60_000;      // no answer for this long: give up
const DOWNLOAD_MS = 5 * 60_000; // the same while downloading, between two progress reports

let pending = new Map(); // "YYYY-MM-DD HH" -> Map(domain -> count), not yet in storage
let saveTimer = null;
let sendTimer = null;
let sending = false;

function hourKey(d = new Date()) {
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}`;
}

/** Called for every request the extension blocked. */
export function countBlocked(url) {
  let host;
  try {
    host = new URL(url).hostname.toLowerCase().replace(/\.$/, '');
  } catch {
    return;
  }
  if (!host || !/^[a-z0-9_.-]{1,253}$/.test(host)) return;
  const key = hourKey();
  if (!pending.has(key)) pending.set(key, new Map());
  const m = pending.get(key);
  m.set(host, (m.get(host) || 0) + 1);
  if (!saveTimer) saveTimer = setTimeout(saveQueue, 1000);
  if (!sendTimer) sendTimer = setTimeout(sendQueue, SEND_DELAY_MS);
}

async function loadQueue() {
  const { [QUEUE_KEY]: q = [] } = await chrome.storage.local.get(QUEUE_KEY);
  return Array.isArray(q) ? q : [];
}

// Changes to the stored queue are read-then-write, so they run one after the other.
let queueLock = Promise.resolve();
/** Store what `change(queue)` returns. */
export function editQueue(change) {
  const run = queueLock.then(async () => {
    const queue = await change(await loadQueue());
    await chrome.storage.local.set({ [QUEUE_KEY]: queue });
    return queue;
  });
  queueLock = run.catch(() => {});
  return run;
}

/** Move in-memory counts into the stored queue (merged into open batches). */
function saveQueue() {
  clearTimeout(saveTimer);
  saveTimer = null;
  return pending.size ? editQueue(addPending) : queueLock;
}

function addPending(queue) {
  const adds = pending;
  pending = new Map();
  for (const [hour, domains] of adds) {
    // Only a batch without an id is still open; one with an id may already
    // be on its way and must not change.
    let batch = queue.find((b) => !b.id && b.hour === hour);
    if (!batch) {
      batch = { id: null, hour, domains: {} };
      queue.push(batch);
    }
    for (const [d, n] of domains) {
      if (d in batch.domains || Object.keys(batch.domains).length < MAX_DOMAINS_PER_BATCH) {
        batch.domains[d] = (batch.domains[d] || 0) + n;
      }
    }
  }
  const oldest = hourKey(new Date(Date.now() - MAX_AGE_HOURS * 3600_000));
  return queue.filter((b) => b.hour >= oldest);
}

/** Store everything and give every batch its id, so a backup of the queue can
 *  be sent from somewhere else without being counted twice. */
export async function closeBatches() {
  await saveQueue();
  return editQueue((queue) => queue.map((b) => (b.id ? b : { ...b, id: crypto.randomUUID() })));
}

function sendNative(message) {
  return new Promise((resolve, reject) => {
    chrome.runtime.sendNativeMessage(HOST, message, (reply) => {
      if (chrome.runtime.lastError) reject(new Error(chrome.runtime.lastError.message));
      else if (!reply || reply.ok !== true) reject(new Error(reply?.error || 'no reply'));
      else resolve(reply);
    });
  });
}

/** There is no desktop app to talk to, or it's too old. The text says which. */
export class NoApp extends Error {}

/**
 * A connection for several messages: `ask` sends one and waits for its answer
 * (`onProgress` gets the 0..1 reports in between). Close it when done.
 */
export function connectHost() {
  const port = chrome.runtime.connectNative(HOST);
  let waiting = null;
  let gone = null;
  let answered = false;
  let timer = null;
  const wait = () => {
    clearTimeout(timer);
    if (waiting) timer = setTimeout(() => { port.disconnect(); lost(); }, waiting.onProgress ? DOWNLOAD_MS : ANSWER_MS);
  };
  const lost = () => {
    gone = answered ? new Error('The connection to the Snip app was lost. Try again.')
      : new NoApp('The Snip app isn\'t installed on this computer, or can\'t be started.');
    waiting?.reject(gone);
    waiting = null;
    wait();
  };
  port.onMessage.addListener((m) => {
    if (!waiting) return;
    if (typeof m?.progress === 'number') { waiting.onProgress?.(m.progress); wait(); return; }
    const { resolve, reject } = waiting;
    waiting = null;
    answered = true;
    wait();
    if (m?.ok === true) resolve(m);
    else if (/unknown message type/.test(m?.error)) reject(new NoApp('The Snip app on this computer is too old for this.')); // before 1.5.0
    else reject(new Error(m?.error || 'The Snip app gave no answer.'));
  });
  port.onDisconnect.addListener(() => {
    void chrome.runtime.lastError; // read it, or Chrome logs it as an error
    lost();
  });
  return {
    ask: (message, onProgress) => new Promise((resolve, reject) => {
      if (gone) { reject(gone); return; }
      waiting = { resolve, reject, onProgress };
      wait();
      port.postMessage(message);
    }),
    close: () => { clearTimeout(timer); port.disconnect(); }
  };
}

/** Send every stored batch, oldest first. Stops at the first failure. */
export async function sendQueue() {
  sendTimer = null;
  if (sending) return;
  sending = true;
  try {
    // The ids are stored BEFORE sending: a retry after a crash reuses them.
    for (const batch of await closeBatches()) {
      try {
        await sendNative({ type: 'counts', batch_id: batch.id, hour: batch.hour, domains: batch.domains });
      } catch (err) {
        // Desktop app not installed / not reachable: keep everything for later.
        await chrome.storage.local.set({ desktopBridge: { ok: false, error: err.message, at: Date.now() } });
        return;
      }
      await editQueue((queue) => queue.filter((b) => b.id !== batch.id));
      await chrome.storage.local.set({ desktopBridge: { ok: true, at: Date.now() } });
    }
  } finally {
    sending = false;
  }
}

/** Retry once a minute even when the browser is idle. */
export function startBridge() {
  chrome.alarms.create(ALARM, { periodInMinutes: 1 });
  chrome.alarms.onAlarm.addListener((a) => {
    if (a.name === ALARM) sendQueue();
  });
}
