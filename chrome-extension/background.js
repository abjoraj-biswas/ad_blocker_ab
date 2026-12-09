/**
 * Snip background service worker (Manifest V3).
 *
 * Responsibilities:
 *  - Global ON/OFF: enable/disable the static rulesets ("default" and
 *    "youtube") + dynamic rules.
 *  - Per-site pause: dynamic `allowAllRequests` rules (the allowlist).
 *  - Custom block domains: dynamic `block` rules.
 *  - Badge: Chrome's built-in blocked-count badge (setExtensionActionOptions).
 *  - Stats: per-tab blocked counts + an all-time total saved in storage.
 *  - Message API for the popup, options page and content scripts.
 *
 *  - Desktop bridge: blocked counts go to the Snip desktop app on this
 *    computer (native messaging) for its lifetime statistics.
 *
 * No network requests are made from here, ever.
 */
import { countBlocked, sendQueue, startBridge } from './desktop-bridge.js';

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
  totalBlocked: 0 // all-time counter
};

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
  return { ...DEFAULT_SETTINGS, ...stored };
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
// restarts, cleared when the browser closes). The all-time total lives in
// chrome.storage.local and is written with a short debounce.

let pendingTotal = 0;
let flushTimer = null;
const pendingTab = new Map(); // tabId -> count not yet flushed

function isBlockingRule(rule) {
  // Static ruleset = all block rules. Dynamic: only custom block rules count.
  if (STATIC_RULESET_IDS.includes(rule.rulesetId)) return true;
  return rule.ruleId >= CUSTOM_RULE_BASE;
}

async function flushStats() {
  flushTimer = null;
  const add = pendingTotal;
  pendingTotal = 0;
  const tabAdds = new Map(pendingTab);
  pendingTab.clear();

  if (add > 0) {
    const { totalBlocked } = await chrome.storage.local.get({ totalBlocked: 0 });
    await chrome.storage.local.set({ totalBlocked: totalBlocked + add });
  }
  if (tabAdds.size) {
    const { tabCounts = {} } = await chrome.storage.session.get('tabCounts');
    for (const [tabId, n] of tabAdds) tabCounts[tabId] = (tabCounts[tabId] || 0) + n;
    await chrome.storage.session.set({ tabCounts });
  }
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
    pendingTotal++;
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
  if (add) list.add(d);
  else list.delete(d);
  await chrome.storage.local.set({ [key]: uniqueSorted([...list]) });
  await syncRules();
  return d;
}

async function exportSettings() {
  const { enabled, allowlist, customBlock, totalBlocked } = await getSettings();
  return {
    app: 'Snip',
    version: 1,
    exportedAt: new Date().toISOString(),
    enabled,
    allowlist,
    customBlock,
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
      staticRules: (await chrome.declarativeNetRequest.getEnabledRulesets()).length > 0
    };
  },

  /** YouTube content scripts: ads removed from the player data or skipped. */
  async countYouTubeAds({ count }, sender) {
    const n = Number(count);
    if (!Number.isInteger(n) || n < 1 || n > 1000) throw new Error('bad count');
    const { enabled } = await getSettings();
    if (!enabled) return { counted: 0 };
    pendingTotal += n;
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
      const { allowlist } = await getSettings();
      const remaining = allowlist.filter((d) => !(host === d || host.endsWith('.' + d)));
      await chrome.storage.local.set({ allowlist: remaining });
      await syncRules();
    }
    return { paused };
  },

  async getSettings() {
    return getSettings();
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
    pendingTotal = 0;
    pendingTab.clear();
    await chrome.storage.local.set({ totalBlocked: 0 });
    await chrome.storage.session.set({ tabCounts: {} });
    return { totalBlocked: 0 };
  }
};

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  const handler = handlers[msg?.type];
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
  const current = await chrome.storage.local.get(null);
  const missing = {};
  for (const [k, v] of Object.entries(DEFAULT_SETTINGS)) if (!(k in current)) missing[k] = v;
  if (Object.keys(missing).length) await chrome.storage.local.set(missing);
  await syncRules();
});

chrome.runtime.onStartup.addListener(() => syncRules());

startBridge();
sendQueue();
