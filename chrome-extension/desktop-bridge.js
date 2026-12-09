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
 */

const HOST = 'com.snip.stats';
const QUEUE_KEY = 'desktopQueue';
const MAX_AGE_HOURS = 24 * 30; // drop counts the app hasn't collected after 30 days
const MAX_DOMAINS_PER_BATCH = 5000;
const SEND_DELAY_MS = 15_000;
const ALARM = 'desktop-bridge';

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

/** Move in-memory counts into the stored queue (merged into open batches). */
async function saveQueue() {
  saveTimer = null;
  if (!pending.size) return;
  const adds = pending;
  pending = new Map();
  const queue = await loadQueue();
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
  await chrome.storage.local.set({ [QUEUE_KEY]: queue.filter((b) => b.hour >= oldest) });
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

/** Send every stored batch, oldest first. Stops at the first failure. */
export async function sendQueue() {
  sendTimer = null;
  if (sending) return;
  sending = true;
  try {
    await saveQueue();
    let queue = await loadQueue();
    for (const batch of queue) {
      if (!batch.id) {
        batch.id = crypto.randomUUID();
        // Store the id BEFORE sending: a retry after a crash reuses it.
        await chrome.storage.local.set({ [QUEUE_KEY]: queue });
      }
      try {
        await sendNative({ type: 'counts', batch_id: batch.id, hour: batch.hour, domains: batch.domains });
      } catch (err) {
        // Desktop app not installed / not reachable: keep everything for later.
        await chrome.storage.local.set({ desktopBridge: { ok: false, error: err.message, at: Date.now() } });
        return;
      }
      queue = (await loadQueue()).filter((b) => b.id !== batch.id);
      await chrome.storage.local.set({ [QUEUE_KEY]: queue, desktopBridge: { ok: true, at: Date.now() } });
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
