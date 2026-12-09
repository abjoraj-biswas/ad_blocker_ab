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
 *  - the EasyList line parser behaves as expected
 * Exits with code 1 if anything fails.
 */
import { readFileSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { parseFilterLine, collapseDomains } from './build-rules.js';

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

// --- rules.json --------------------------------------------------------------
const rules = readJSON('rules/rules.json');
if (rules) {
  if (!Array.isArray(rules)) {
    fail('rules.json must be an array');
  } else {
    if (rules.length < MIN_RULES) fail(`only ${rules.length} rules; need at least ${MIN_RULES}`);
    if (rules.length >= MAX_STATIC_RULES) fail(`${rules.length} rules exceeds the ${MAX_STATIC_RULES} static limit`);

    const seenIds = new Set();
    const seenDomains = new Set();
    rules.forEach((rule, idx) => {
      const where = `rule[${idx}] (id ${rule?.id})`;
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
      if (!cond.requestDomains && !cond.urlFilter && !cond.regexFilter) {
        fail(`${where}: rule has no requestDomains/urlFilter/regexFilter`);
      }
    });

    // Spot-check that the headline domains from the spec are present.
    for (const must of ['doubleclick.net', 'googlesyndication.com', 'taboola.com', 'outbrain.com',
      'criteo.com', 'amazon-adsystem.com', 'adnxs.com', 'pubmatic.com', 'hotjar.com']) {
      if (!seenDomains.has(must)) fail(`rules.json is missing required domain ${must}`);
    }
  }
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
console.log(`✓ rules.json OK (${rules.length} rules, unique IDs, valid resourceTypes, < ${MAX_STATIC_RULES})`);
console.log('✓ EasyList parser self-test OK');
