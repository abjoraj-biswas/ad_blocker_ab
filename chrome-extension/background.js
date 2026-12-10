/**
 * Snip background service worker (Manifest V3).
 *
 * Responsibilities:
 *  - Global ON/OFF: enable/disable the static rulesets ("default" and
 *    "youtube") + dynamic rules.
 *  - Per-site pause: dynamic `allowAllRequests` rules (the allowlist).
 *  - Custom block domains: dynamic `block` rules.
 *  - Badge: Chrome's built-in blocked-count badge (setExtensionActionOptions).
 *  - Stats: per-tab blocked counts, plus all-time totals and a daily history
 *    (lib/stats.js) saved in storage.
 *  - Message API for the popup, options page and content scripts.
 *
 *  - Desktop bridge: blocked counts go to the Snip desktop app on this
 *    computer (native messaging) for its lifetime statistics.
 *
 *  - Updates (updates.js): once a day a look at Snip's releases on GitHub, the
 *    only network request Snip makes. Nothing about you is sent.
 */
import { countBlocked, sendQueue, startBridge } from './desktop-bridge.js';
import { noteStatsReset, offeredVersion, startUpdates, updateHandlers } from './updates.js';
import { addToHistory, addDays, cleanHistory, KEEP_DAYS, localDay, planMigration, toCount } from './lib/stats.js';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------
const STATIC_RULESET_ID = 'default';
// Static rulesets switched on and off together: everything + YouTube's ad endpoints.
const STATIC_RULESET_IDS = [STATIC_RULESET_ID, 'youtube'];
// How YouTube video/feed ads removed by the content scripts show up in the
// desktop app's "top blocked" list (they are removed from data, not requests).
const YOUTUBE_ADS_LABEL = 'https://youtube-video-ads/';
const ALLOW_RULE_BASE = 1_000_000; // dynamic allowlist rule IDs start here
const CUSTOM_RULE_BASE = 2_000_000; // dynamic custom block rule IDs start here
const ALLOW_PRIORITY = 100; // must beat the block rules (priority 1)

// Same list the static ruleset uses (everything but main_frame).
const BLOCK_RESOURCE_TYPES = [
  'sub_frame', 'stylesheet', 'script', 'image', 'font', 'object',
  'xmlhttprequest', 'ping', 'csp_report', 'media', 'websocket',
  'webtransport', 'webbundle', 'other'
];

const DEFAULT_SETTINGS = {
  enabled: true,
  allowlist: [], // domains where blocking is paused
  customBlock: [], // extra domains to block
  // When each domain was added: { "example.com": "2026-12-09T10:00:00.000Z" }.
  // Kept apart from the lists, which the content scripts and older exports use
  // as plain strings. Domains added before v1.1.3 have no date.
  allowlistDates: {},
  customBlockDates: {},
  totalBlocked: 0, // all-time counter
  youtubeBlocked: 0 // all-time YouTube ads (also part of totalBlocked)
};
const DATES_KEY = { allowlist: 'allowlistDates', customBlock: 'customBlockDates' };

const DOMAIN_RE = /^(?=.{1,253}$)(?!-)[a-z0-9-]{1,63}(?:\.[a-z0-9-]{1,63})+$/;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/** Normalise user input or a URL into a bare domain ("https://www.x.com/a" -> "x.com"). */
function normalizeDomain(input) {
  if (typeof input !== 'string') return null;
  let s = input.trim().toLowerCase();
  if (!s) return null;
  try {
    if (s.includes('://')) s = new URL(s).hostname;
  } catch {
    return null;
  }
  s = s.split('/')[0].split(':')[0].replace(/^\*\./, '').replace(/^www\./, '').replace(/\.$/, '');
  return DOMAIN_RE.test(s) ? s : null;
}

/** Hostname of a tab URL, or null for chrome://, file://, etc. */
function hostFromUrl(url) {
  try {
    const u = new URL(url);
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return null;
    return u.hostname.replace(/^www\./, '');
  } catch {
    return null;
  }
}

/** Is `host` covered by any allowlisted domain (exact or subdomain)? */
function isHostAllowlisted(host, allowlist) {
  if (!host) return false;
  return allowlist.some((d) => host === d || host.endsWith('.' + d));
}

async function getSettings() {
  const stored = await chrome.storage.local.get(DEFAULT_SETTINGS);
  return {
    ...DEFAULT_SETTINGS,
    ...stored,
    totalBlocked: toCount(stored.totalBlocked),
    youtubeBlocked: toCount(stored.youtubeBlocked)
  };
}

function uniqueSorted(list) {
  return [...new Set(list)].sort();
}

// ---------------------------------------------------------------------------
// Rule management
// ---------------------------------------------------------------------------

/**
 * Rebuild all dynamic rules from storage. Idempotent: it removes every
 * dynamic rule we own and re-adds the ones that should exist.
 */
async function syncRules() {
  const { enabled, allowlist, customBlock } = await getSettings();

  // 1) Static ruleset on/off.
  await chrome.declarativeNetRequest.updateEnabledRulesets(
    enabled
      ? { enableRulesetIds: STATIC_RULESET_IDS }
      : { disableRulesetIds: STATIC_RULESET_IDS }
  );

  // 2) Dynamic rules (allowlist + custom block). None when disabled.
  const addRules = [];
  if (enabled) {
    allowlist.forEach((domain, i) => {
      addRules.push({
        id: ALLOW_RULE_BASE + i,
        priority: ALLOW_PRIORITY,
        action: { type: 'allowAllRequests' },
        // allowAllRequests only accepts main_frame / sub_frame. Allowing the
        // frame allows every request that frame makes.
        condition: { requestDomains: [domain], resourceTypes: ['main_frame', 'sub_frame'] }
      });
    });
    customBlock.forEach((domain, i) => {
      addRules.push({
        id: CUSTOM_RULE_BASE + i,
        priority: 1,
        action: { type: 'block' },
        condition: { requestDomains: [domain], resourceTypes: BLOCK_RESOURCE_TYPES }
      });
    });
  }
  const existing = await chrome.declarativeNetRequest.getDynamicRules();
  await chrome.declarativeNetRequest.updateDynamicRules({
    removeRuleIds: existing.map((r) => r.id),
    addRules
  });

  await updateBadgeMode(enabled);
}

/** Show Chrome's per-tab blocked count when ON, an "OFF" badge when OFF. */
async function updateBadgeMode(enabled) {
  await chrome.declarativeNetRequest.setExtensionActionOptions({
    displayActionCountAsBadgeText: enabled
  });
  await chrome.action.setBadgeBackgroundColor({ color: enabled ? '#e5383b' : '#6b7280' });
  await chrome.action.setBadgeText({ text: enabled ? '' : 'off' });
  if (chrome.action.setBadgeTextColor) {
    await chrome.action.setBadgeTextColor({ color: '#ffffff' });
  }
}

// ---------------------------------------------------------------------------
// Statistics
// ---------------------------------------------------------------------------
// Per-tab counts live in chrome.storage.session (survives service-worker
// restarts, cleared when the browser closes). The totals live in
// chrome.storage.local and are written with a short debounce.

const pendingDays = new Map(); // local date -> { total, youtube } not yet flushed
let flushTimer = null;
const pendingTab = new Map(); // tabId -> count not yet flushed

function addPending(total, youtube = 0) {
  const day = localDay();
  const d = pendingDays.get(day) || { total: 0, youtube: 0 };
  pendingDays.set(day, { total: d.total + total, youtube: d.youtube + youtube });
}

function isBlockingRule(rule) {
  // Static ruleset = all block rules. Dynamic: only custom block rules count.
  if (STATIC_RULESET_IDS.includes(rule.rulesetId)) return true;
  return rule.ruleId >= CUSTOM_RULE_BASE;
}

// Storage updates are read-then-write, so they run one after the other.
let statsQueue = Promise.resolve();
function queueStats(job) {
  const run = statsQueue.then(job);
  statsQueue = run.catch(() => {});
  return run;
}

function flushStats() {
  clearTimeout(flushTimer);
  flushTimer = null;
  return queueStats(writeStats);
}

async function writeStats() {
  const days = Object.fromEntries(pendingDays);
  pendingDays.clear();
  const tabAdds = new Map(pendingTab);
  pendingTab.clear();

  const added = Object.values(days);
  if (added.length) {
    const { totalBlocked, youtubeBlocked, history } =
      await chrome.storage.local.get(['totalBlocked', 'youtubeBlocked', 'history']);
    await chrome.storage.local.set({
      totalBlocked: added.reduce((sum, d) => sum + d.total, toCount(totalBlocked)),
      youtubeBlocked: added.reduce((sum, d) => sum + d.youtube, toCount(youtubeBlocked)),
      history: addToHistory(history, days, localDay())
    });
  }
  if (tabAdds.size) {
    const { tabCounts = {} } = await chrome.storage.session.get('tabCounts');
    for (const [tabId, n] of tabAdds) tabCounts[tabId] = (tabCounts[tabId] || 0) + n;
    await chrome.storage.session.set({ tabCounts });
  }
}

/** Repair or fill in counters, history and first-use date (older installs). */
function migrateStats() {
  return queueStats(async () => {
    const { set, remove } = planMigration(await chrome.storage.local.get(null));
    if (Object.keys(set).length) await chrome.storage.local.set(set);
    if (remove.length) await chrome.storage.local.remove(remove);
  });
}

function scheduleFlush() {
  if (!flushTimer) flushTimer = setTimeout(flushStats, 750);
}

// onRuleMatchedDebug is available to unpacked extensions that have the
// declarativeNetRequestFeedback permission, which is exactly how this
// personal extension is installed.
if (chrome.declarativeNetRequest.onRuleMatchedDebug) {
  chrome.declarativeNetRequest.onRuleMatchedDebug.addListener((info) => {
    if (!isBlockingRule(info.rule)) return;
    addPending(1);
    countBlocked(info.request.url);
    const tabId = info.request.tabId;
    if (tabId >= 0) pendingTab.set(tabId, (pendingTab.get(tabId) || 0) + 1);
    scheduleFlush();
  });
}

/** Blocked count for one tab (debug counter, or getMatchedRules fallback). */
async function getTabCount(tabId) {
  if (chrome.declarativeNetRequest.onRuleMatchedDebug) {
    const { tabCounts = {} } = await chrome.storage.session.get('tabCounts');
    return (tabCounts[tabId] || 0) + (pendingTab.get(tabId) || 0);
  }
  try {
    const { rulesMatchedInfo } = await chrome.declarativeNetRequest.getMatchedRules({ tabId });
    return rulesMatchedInfo.filter((m) => isBlockingRule(m.rule)).length;
  } catch {
    return 0;
  }
}

/** The website tab used last: { host, count }, or null if there is none. */
async function getLastPage() {
  const tabs = await chrome.tabs.query({ url: ['http://*/*', 'https://*/*'] });
  // lastAccessed needs Chrome 121; without it we can't tell which tab it was.
  const [last] = tabs.filter((t) => t.lastAccessed).sort((a, b) => b.lastAccessed - a.lastAccessed);
  return last ? { host: hostFromUrl(last.url), count: toCount(await getTabCount(last.id)) } : null;
}

async function resetTabCount(tabId) {
  pendingTab.delete(tabId);
  const { tabCounts = {} } = await chrome.storage.session.get('tabCounts');
  if (tabId in tabCounts) {
    delete tabCounts[tabId];
    await chrome.storage.session.set({ tabCounts });
  }
}

// A new top-level navigation starts a fresh per-page count.
chrome.tabs.onUpdated.addListener((tabId, changeInfo) => {
  if (changeInfo.status === 'loading' && changeInfo.url) resetTabCount(tabId);
});
chrome.tabs.onRemoved.addListener((tabId) => resetTabCount(tabId));

// ---------------------------------------------------------------------------
// Settings mutations (used by popup + options)
// ---------------------------------------------------------------------------

async function updateList(key, domain, add) {
  const d = normalizeDomain(domain);
  if (!d) throw new Error(`"${domain}" is not a valid domain`);
  const settings = await getSettings();
  const list = new Set(settings[key]);
  const dates = { ...settings[DATES_KEY[key]] };
  if (add) {
    if (!list.has(d)) dates[d] = new Date().toISOString();
    list.add(d);
  } else {
    list.delete(d);
    delete dates[d];
  }
  await chrome.storage.local.set({ [key]: uniqueSorted([...list]), [DATES_KEY[key]]: dates });
  await syncRules();
  return d;
}

async function exportSettings() {
  const { enabled, allowlist, customBlock, allowlistDates, customBlockDates, totalBlocked } = await getSettings();
  return {
    app: 'Snip',
    version: 1,
    exportedAt: new Date().toISOString(),
    enabled,
    allowlist,
    customBlock,
    allowlistDates,
    customBlockDates,
    totalBlocked
  };
}

// Accepts files from any version, including MyAdBlocker exports (before the
// rename to Snip): only the fields below are read, never the app name.
async function importSettings(data) {
  if (!data || typeof data !== 'object') throw new Error('File is not a settings object');
  const clean = (list) =>
    Array.isArray(list) ? uniqueSorted(list.map(normalizeDomain).filter(Boolean)) : [];
  const next = {
    enabled: typeof data.enabled === 'boolean' ? data.enabled : true,
    allowlist: clean(data.allowlist),
    customBlock: clean(data.customBlock)
  };
  // Dates: from the file, else the one we already have, else none (files
  // exported before v1.1.3 have no dates).
  const current = await getSettings();
  for (const [key, datesKey] of Object.entries(DATES_KEY)) {
    next[datesKey] = {};
    for (const d of next[key]) {
      const inFile = data[datesKey]?.[d];
      const valid = typeof inFile === 'string' && !Number.isNaN(Date.parse(inFile));
      const date = valid ? new Date(inFile).toISOString() : current[datesKey][d];
      if (date) next[datesKey][d] = date;
    }
  }
  if (Number.isFinite(data.totalBlocked) && data.totalBlocked >= 0) {
    next.totalBlocked = Math.floor(data.totalBlocked);
  }
  await chrome.storage.local.set(next);
  await syncRules();
  return next;
}

// ---------------------------------------------------------------------------
// Message API
// ---------------------------------------------------------------------------

const handlers = {
  /** Popup: everything it needs to render. */
  async getPopupState({ tabId, url }) {
    const settings = await getSettings();
    await flushStats();
    const host = hostFromUrl(url);
    return {
      enabled: settings.enabled,
      host,
      paused: isHostAllowlisted(host, settings.allowlist),
      pageBlocked: tabId != null ? await getTabCount(tabId) : 0,
      totalBlocked: settings.totalBlocked,
      staticRules: (await chrome.declarativeNetRequest.getEnabledRulesets()).length > 0,
      update: await offeredVersion()
    };
  },

  /** YouTube content scripts: ads removed from the player data or skipped. */
  async countYouTubeAds({ count }, sender) {
    const n = Number(count);
    if (!Number.isInteger(n) || n < 1 || n > 1000) throw new Error('bad count');
    const { enabled } = await getSettings();
    if (!enabled) return { counted: 0 };
    addPending(n, n);
    for (let i = 0; i < n; i++) countBlocked(YOUTUBE_ADS_LABEL);
    const tabId = sender.tab?.id;
    if (tabId >= 0) {
      pendingTab.set(tabId, (pendingTab.get(tabId) || 0) + n);
      // Add them to the toolbar badge too (it otherwise counts network blocks only).
      chrome.declarativeNetRequest
        .setExtensionActionOptions({ tabUpdate: { tabId, increment: n } })
        .catch(() => {});
    }
    scheduleFlush();
    return { counted: n };
  },

  /** Content scripts: should I run on this page? */
  async getPageState(_msg, sender) {
    const settings = await getSettings();
    const host = hostFromUrl(sender.tab?.url || sender.url || '');
    return { enabled: settings.enabled, paused: isHostAllowlisted(host, settings.allowlist) };
  },

  async setEnabled({ enabled }) {
    await chrome.storage.local.set({ enabled: !!enabled });
    await syncRules();
    return { enabled: !!enabled };
  },

  /** Pause/resume the site of a URL. Removes any allowlist entry that covers it. */
  async setSitePaused({ url, paused }) {
    const host = hostFromUrl(url);
    if (!host) throw new Error('This page cannot be paused');
    if (paused) {
      await updateList('allowlist', host, true);
    } else {
      const { allowlist, allowlistDates } = await getSettings();
      const remaining = allowlist.filter((d) => !(host === d || host.endsWith('.' + d)));
      const dates = Object.fromEntries(Object.entries(allowlistDates).filter(([d]) => remaining.includes(d)));
      await chrome.storage.local.set({ allowlist: remaining, allowlistDates: dates });
      await syncRules();
    }
    return { paused };
  },

  /** Options page: settings, dates and counters. */
  async getSettings() {
    await migrateStats();
    await flushStats();
    const { history, firstUse } = await chrome.storage.local.get(['history', 'firstUse']);
    const page = await getLastPage();
    return {
      ...await getSettings(),
      blockedToday: toCount(history?.[localDay()]?.total),
      pageBlocked: page ? page.count : null,
      pageHost: page ? page.host : null,
      firstUse
    };
  },

  /** Options page chart: the last `days` days that have counts (lib/stats.js). */
  async getHistory({ days }) {
    await flushStats();
    const today = localDay();
    const oldest = addDays(today, 1 - Math.min(KEEP_DAYS, toCount(days) || KEEP_DAYS));
    const { history } = await chrome.storage.local.get('history');
    return {
      today,
      history: Object.fromEntries(Object.entries(cleanHistory(history)).filter(([day]) => day >= oldest))
    };
  },
  async addAllow({ domain }) {
    return updateList('allowlist', domain, true);
  },
  async removeAllow({ domain }) {
    return updateList('allowlist', domain, false);
  },
  async addCustom({ domain }) {
    return updateList('customBlock', domain, true);
  },
  async removeCustom({ domain }) {
    return updateList('customBlock', domain, false);
  },
  async exportSettings() {
    return exportSettings();
  },
  async importSettings({ data }) {
    return importSettings(data);
  },
  async resetStats() {
    return queueStats(async () => {
      pendingDays.clear();
      pendingTab.clear();
      await chrome.storage.local.set({ totalBlocked: 0, youtubeBlocked: 0, history: {}, imports: {} });
      await noteStatsReset();
      await chrome.storage.session.set({ tabCounts: {} });
      return { totalBlocked: 0 };
    });
  }
};

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  // Updates and full backups only for Snip's own pages, not for content scripts.
  const ownPage = sender.url?.startsWith(chrome.runtime.getURL(''));
  const handler = handlers[msg?.type] || (ownPage && updateHandlers[msg?.type]);
  if (!handler) return false;
  handler(msg, sender)
    .then((result) => sendResponse({ ok: true, result }))
    .catch((err) => sendResponse({ ok: false, error: err.message || String(err) }));
  return true; // keep the channel open for the async response
});

// ---------------------------------------------------------------------------
// Lifecycle
// ---------------------------------------------------------------------------

chrome.runtime.onInstalled.addListener(async () => {
  // Fill in any missing defaults without overwriting existing settings.
  await queueStats(async () => {
    const current = await chrome.storage.local.get(null);
    const missing = {};
    for (const [k, v] of Object.entries(DEFAULT_SETTINGS)) if (!(k in current)) missing[k] = v;
    if (Object.keys(missing).length) await chrome.storage.local.set(missing);
  });
  await syncRules();
});

chrome.runtime.onStartup.addListener(() => syncRules());

startUpdates({ queueStats, flushStats, syncRules }); // first: it looks at the storage as it was left
migrateStats();
startBridge();
sendQueue();
