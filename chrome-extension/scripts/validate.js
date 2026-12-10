#!/usr/bin/env node
/**
 * validate.js: sanity-check the extension before loading it in Chrome.
 *
 *   node scripts/validate.js
 *
 * Checks:
 *  - manifest.json and rules/rules.json are valid JSON
 *  - manifest is MV3 and every file it references exists
 *  - rules: unique integer IDs >= 1, valid action types, valid resourceTypes,
 *    valid domains, at least 150 rules and below Chrome's 30,000 static limit
 *  - rules/youtube.json: valid rules that block YouTube's ad endpoints and
 *    never match video playback (googlevideo.com) or the youtubei API
 *  - content/youtube-main.js runs in the page's MAIN world at document_start
 *  - the "key" gives the ID that the desktop app expects (another ID would be
 *    another extension for Chrome, without the user's data), updates come from
 *    Snip's own releases, and no private key is in the folder
 *  - the EasyList line parser behaves as expected
 * Exits with code 1 if anything fails.
 */
import { createHash } from 'node:crypto';
import { readdirSync, readFileSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { parseFilterLine, collapseDomains } from './build-rules.js';
import { LATEST_URL } from '../lib/release.js';

const ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');

// Every value Chrome accepts for chrome.declarativeNetRequest.ResourceType.
const VALID_RESOURCE_TYPES = new Set([
  'main_frame', 'sub_frame', 'stylesheet', 'script', 'image', 'font', 'object',
  'xmlhttprequest', 'ping', 'csp_report', 'media', 'websocket', 'webtransport',
  'webbundle', 'other'
]);
const VALID_ACTIONS = new Set([
  'block', 'redirect', 'allow', 'upgradeScheme', 'modifyHeaders', 'allowAllRequests'
]);
const DOMAIN_RE = /^(?=.{1,253}$)(?!-)[a-z0-9-]{1,63}(?:\.[a-z0-9-]{1,63})+$/;
const MIN_RULES = 150;
const MAX_STATIC_RULES = 30000;

const errors = [];
const fail = (msg) => errors.push(msg);

function readJSON(rel) {
  const file = path.join(ROOT, rel);
  try {
    return JSON.parse(readFileSync(file, 'utf8'));
  } catch (err) {
    fail(`${rel}: ${err.message}`);
    return null;
  }
}

function checkFile(rel, what) {
  if (!existsSync(path.join(ROOT, rel))) fail(`manifest references missing ${what}: ${rel}`);
}

// --- manifest.json -----------------------------------------------------------
const manifest = readJSON('manifest.json');
if (manifest) {
  if (manifest.manifest_version !== 3) fail('manifest_version must be 3');
  for (const key of ['name', 'version', 'description']) {
    if (!manifest[key]) fail(`manifest is missing "${key}"`);
  }
  const perms = manifest.permissions || [];
  if (!perms.includes('declarativeNetRequest')) fail('missing declarativeNetRequest permission');
  if (perms.includes('webRequestBlocking')) fail('webRequestBlocking is not allowed in MV3');

  Object.values(manifest.icons || {}).forEach((f) => checkFile(f, 'icon'));
  Object.values(manifest.action?.default_icon || {}).forEach((f) => checkFile(f, 'icon'));
  if (manifest.action?.default_popup) checkFile(manifest.action.default_popup, 'popup');
  if (manifest.options_page) checkFile(manifest.options_page, 'options page');
  if (manifest.background?.service_worker) checkFile(manifest.background.service_worker, 'service worker');
  for (const cs of manifest.content_scripts || []) {
    (cs.js || []).forEach((f) => checkFile(f, 'content script'));
    (cs.css || []).forEach((f) => checkFile(f, 'content CSS'));
  }
  const resources = manifest.declarative_net_request?.rule_resources || [];
  if (!resources.length) fail('no declarative_net_request.rule_resources');
  const ids = new Set();
  for (const r of resources) {
    if (ids.has(r.id)) fail(`duplicate ruleset id "${r.id}"`);
    ids.add(r.id);
    checkFile(r.path, 'ruleset');
  }
}

// --- updates -----------------------------------------------------------------
if (manifest) {
  const digest = createHash('sha256').update(Buffer.from(manifest.key || '', 'base64')).digest('hex').slice(0, 32);
  const id = [...digest].map((c) => String.fromCharCode(97 + parseInt(c, 16))).join('');
  const shared = readFileSync(path.join(ROOT, '..', 'desktop-shared', 'extension_files.py'), 'utf8');
  if (!shared.includes(`EXTENSION_ID = "${id}"`)) fail(`the "key" gives the ID ${id}, which the desktop app doesn't know. Never change the key.`);
  if (!/^\d+\.\d+\.\d+$/.test(manifest.version)) fail('version must look like 1.5.0');
  for (const p of ['alarms', 'storage', 'nativeMessaging']) if (!manifest.permissions?.includes(p)) fail(`missing ${p} permission`);
}
if (LATEST_URL !== 'https://api.github.com/repos/abjoraj-biswas/snip/releases/latest') fail(`unexpected update address ${LATEST_URL}`);
for (const f of readdirSync(ROOT, { recursive: true })) if (/\.pem$/.test(f)) fail(`${f}: private keys don't belong here`);

// --- rulesets ----------------------------------------------------------------
/** Checks one ruleset file; returns the rules (or null) and the domains seen. */
function checkRules(rel, { minRules = 1 } = {}) {
  const rules = readJSON(rel);
  const seenDomains = new Set();
  if (!rules) return { rules: null, seenDomains };
  if (!Array.isArray(rules)) {
    fail(`${rel} must be an array`);
    return { rules: null, seenDomains };
  }
  if (rules.length < minRules) fail(`${rel}: only ${rules.length} rules; need at least ${minRules}`);
  const seenIds = new Set();
  rules.forEach((rule, idx) => {
    const where = `${rel} rule[${idx}] (id ${rule?.id})`;
    if (!Number.isInteger(rule.id) || rule.id < 1) fail(`${where}: id must be an integer >= 1`);
    if (seenIds.has(rule.id)) fail(`${where}: duplicate id`);
    seenIds.add(rule.id);
    if (rule.priority !== undefined && (!Number.isInteger(rule.priority) || rule.priority < 1)) {
      fail(`${where}: invalid priority`);
    }
    if (!VALID_ACTIONS.has(rule.action?.type)) fail(`${where}: invalid action "${rule.action?.type}"`);

    const cond = rule.condition || {};
    // Both resourceTypes and excludedResourceTypes must use valid values.
    for (const key of ['resourceTypes', 'excludedResourceTypes']) {
      if (!(key in cond)) continue;
      const types = cond[key];
      if (!Array.isArray(types)) { fail(`${where}: ${key} must be an array`); continue; }
      if (key === 'resourceTypes' && !types.length) fail(`${where}: resourceTypes is empty`);
      types.forEach((t) => {
        if (!VALID_RESOURCE_TYPES.has(t)) fail(`${where}: invalid ${key} value "${t}"`);
      });
      if (new Set(types).size !== types.length) fail(`${where}: duplicate ${key}`);
    }
    if (cond.resourceTypes && cond.excludedResourceTypes) {
      fail(`${where}: resourceTypes and excludedResourceTypes cannot both be set`);
    }
    if (cond.domainType && !['firstParty', 'thirdParty'].includes(cond.domainType)) {
      fail(`${where}: invalid domainType`);
    }
    for (const d of cond.requestDomains || []) {
      if (!DOMAIN_RE.test(d)) fail(`${where}: invalid domain "${d}"`);
      if (seenDomains.has(d)) fail(`${where}: domain "${d}" appears twice`);
      seenDomains.add(d);
    }
    if (cond.urlFilter !== undefined
        && (typeof cond.urlFilter !== 'string' || !/^[\x20-\x7e]+$/.test(cond.urlFilter))) {
      fail(`${where}: urlFilter must be a non-empty ASCII string`);
    }
    if (!cond.requestDomains && !cond.urlFilter && !cond.regexFilter) {
      fail(`${where}: rule has no requestDomains/urlFilter/regexFilter`);
    }
  });
  return { rules, seenDomains };
}

/**
 * A small matcher for DNR urlFilter syntax (||, |, ^, *): enough to check the
 * YouTube rules against example URLs. Case-insensitive, like Chrome's default.
 */
function urlFilterMatches(filter, url) {
  let f = filter.toLowerCase();
  let re = '';
  if (f.startsWith('||')) {
    re = '^[a-z][a-z0-9+.-]*://([^/?#]*\\.)?';
    f = f.slice(2);
  } else if (f.startsWith('|')) {
    re = '^';
    f = f.slice(1);
  }
  const anchoredEnd = f.endsWith('|');
  if (anchoredEnd) f = f.slice(0, -1);
  for (const ch of f) {
    if (ch === '*') re += '.*';
    else if (ch === '^') re += '(?:[^a-z0-9_.%-]|$)';
    else re += ch.replace(/[.*+?^${}()|[\]\\/]/g, '\\$&');
  }
  if (anchoredEnd) re += '$';
  return new RegExp(re).test(url.toLowerCase());
}

const def = checkRules('rules/rules.json', { minRules: MIN_RULES });
const rules = def.rules;
if (rules) {
  if (rules.length >= MAX_STATIC_RULES) fail(`${rules.length} rules exceeds the ${MAX_STATIC_RULES} static limit`);
  // Spot-check that the headline domains from the spec are present.
  for (const must of ['doubleclick.net', 'googlesyndication.com', 'taboola.com', 'outbrain.com',
    'criteo.com', 'amazon-adsystem.com', 'adnxs.com', 'pubmatic.com', 'hotjar.com']) {
    if (!def.seenDomains.has(must)) fail(`rules.json is missing required domain ${must}`);
  }
}

// YouTube: ad endpoints blocked, the video itself never.
const yt = checkRules('rules/youtube.json').rules || [];
const ytBlocks = (url) => yt.some((r) => r.action?.type === 'block' && r.condition?.urlFilter
  && urlFilterMatches(r.condition.urlFilter, url));
const YT_MUST_BLOCK = [
  'https://www.youtube.com/pagead/adview?ai=x',
  'https://www.youtube.com/api/stats/ads?ver=2',
  'https://www.youtube.com/ptracking?html5=1',
  'https://www.youtube.com/get_midroll_info?ei=x',
  'https://googleads.g.doubleclick.net/pagead/id',
  'https://www.googleadservices.com/pagead/conversion/',
  'https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js',
  'https://www.youtube-nocookie.com/pagead/adview'
];
const YT_MUST_ALLOW = [
  'https://rr1---sn-abc.googlevideo.com/videoplayback?expire=1&itag=18',
  'https://www.youtube.com/youtubei/v1/player?prettyPrint=false',
  'https://www.youtube.com/youtubei/v1/next',
  'https://www.youtube.com/youtubei/v1/browse',
  'https://www.youtube.com/youtubei/v1/reel/reel_item_watch',
  'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
  'https://www.youtube.com/s/player/abc/player_ias.vflset/en_US/base.js',
  'https://i.ytimg.com/vi/abc/hqdefault.jpg',
  'https://www.youtube.com/api/stats/watchtime?ns=yt',
  'https://www.youtube.com/api/stats/qoe?event=streamingstats',
  'https://www.youtube.com/api/timedtext?v=abc',
  'https://www.youtube-nocookie.com/embed/abc',
  'https://www.youtube.com/generate_204'
];
for (const u of YT_MUST_BLOCK) if (!ytBlocks(u)) fail(`youtube.json does not block ${u}`);
for (const u of YT_MUST_ALLOW) if (ytBlocks(u)) fail(`youtube.json would break videos: it blocks ${u}`);
for (const r of yt) {
  if ((r.condition?.resourceTypes || []).includes('main_frame')) fail(`youtube.json rule ${r.id} blocks main_frame`);
  if ((r.priority || 1) >= 100) fail(`youtube.json rule ${r.id}: priority must stay below the pause rules (100)`);
}
for (const [f, u, want] of [
  ['||youtube.com/pagead/', 'https://www.youtube.com/pagead/x', true],
  ['||youtube.com/pagead/', 'https://notyoutube.com/pagead/x', false],
  ['||doubleclick.net^', 'https://ad.doubleclick.net/x', true],
  ['||doubleclick.net^', 'https://doubleclick.network/x', false]
]) {
  if (urlFilterMatches(f, u) !== want) fail(`urlFilter self-test: ${f} vs ${u} should be ${want}`);
}

// The YouTube main-world script must run before YouTube's own code.
if (manifest) {
  const main = (manifest.content_scripts || []).find((c) => (c.js || []).includes('content/youtube-main.js'));
  if (!main) fail('content/youtube-main.js is not registered');
  else {
    if (main.world !== 'MAIN') fail('youtube-main.js must run in "world": "MAIN"');
    if (main.run_at !== 'document_start') fail('youtube-main.js must run at document_start');
    if (!main.all_frames) fail('youtube-main.js must run in all frames (embeds)');
    for (const m of ['*://*.youtube.com/*', '*://*.youtube-nocookie.com/*']) {
      if (!(main.matches || []).includes(m)) fail(`youtube-main.js must match ${m}`);
    }
  }
  const ids = (manifest.declarative_net_request?.rule_resources || []).map((r) => r.id);
  if (!ids.includes('youtube')) fail('ruleset "youtube" is not registered');
}

// --- EasyList parser self-test ----------------------------------------------
const parserCases = [
  ['||ads.example.com^', 'ads.example.com'],
  ['||tracker.net^$third-party', 'tracker.net'],
  ['||example.com/ads/*', null], // has a path
  ['@@||good.com^', null], // exception
  ['##.ad-banner', null], // cosmetic
  ['||bad.com^$script,domain=x.com', null], // unsupported options
  ['! comment', null]
];
for (const [line, expected] of parserCases) {
  const got = parseFilterLine(line);
  if (got !== expected) fail(`parseFilterLine(${JSON.stringify(line)}) = ${got}, expected ${expected}`);
}
const collapsed = collapseDomains(['a.com', 'x.a.com', 'b.com', 'b.com']).sort().join(',');
if (collapsed !== 'a.com,b.com') fail(`collapseDomains returned ${collapsed}`);

// --- Report ------------------------------------------------------------------
if (errors.length) {
  console.error(`✗ Validation failed with ${errors.length} problem(s):`);
  errors.forEach((e) => console.error(`  - ${e}`));
  process.exit(1);
}
console.log(`✓ manifest.json OK (MV3, all referenced files exist)`);
console.log(`✓ updates OK (fixed extension ID, Snip's own releases)`);
console.log(`✓ rules.json OK (${rules.length} rules, unique IDs, valid resourceTypes, < ${MAX_STATIC_RULES})`);
console.log(`✓ youtube.json OK (${yt.length} rules; ad endpoints blocked, videoplayback and youtubei API never)`);
console.log('✓ EasyList parser self-test OK');
