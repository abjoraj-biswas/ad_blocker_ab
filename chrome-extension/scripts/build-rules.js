#!/usr/bin/env node
/**
 * build-rules.js: generate rules/rules.json (the static DNR ruleset).
 *
 * Usage:
 *   node scripts/build-rules.js --offline          # curated list only (no network)
 *   node scripts/build-rules.js                    # curated + EasyList domains
 *   node scripts/build-rules.js --privacy          # also add EasyPrivacy domains
 *   node scripts/build-rules.js --max 20000        # custom cap (default 29000)
 *
 * Only "domain-only" network filters are converted, i.e. lines that look like
 *   ||example.com^            or   ||example.com^$third-party
 * Anything with a path, wildcard, regex, exception (@@) or other options is
 * skipped, because those cannot be expressed as a simple requestDomains rule.
 *
 * This script is the ONLY part of the extension that touches the network,
 * and it only runs when you run it by hand.
 */
import { writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { CURATED_DOMAINS } from './curated-domains.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const OUT_FILE = path.join(__dirname, '..', 'rules', 'rules.json');

const EASYLIST_URL = 'https://easylist.to/easylist/easylist.txt';
const EASYPRIVACY_URL = 'https://easylist.to/easylist/easyprivacy.txt';

// Chrome guarantees at least 30,000 enabled static rules per extension.
// Stay below it to leave headroom.
const CHROME_STATIC_LIMIT = 30000;

// Block every resource type except main_frame: typing an ad domain in the
// address bar still works, but no page can load anything from it.
// (excludedResourceTypes keeps rules.json ~3x smaller than listing all 14
// allowed types on each of up to 29k rules.)
export const EXCLUDED_RESOURCE_TYPES = ['main_frame'];

const DOMAIN_RE = /^(?=.{1,253}$)(?!-)[a-z0-9-]{1,63}(?:\.[a-z0-9-]{1,63})+$/;

/** Parse CLI flags into an options object. */
function parseArgs(argv) {
  const opts = { offline: false, privacy: false, max: 29000 };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--offline') opts.offline = true;
    else if (a === '--privacy') opts.privacy = true;
    else if (a === '--max') opts.max = Number(argv[++i]);
    else if (a === '--help' || a === '-h') {
      console.log('Usage: node scripts/build-rules.js [--offline] [--privacy] [--max N]');
      process.exit(0);
    }
  }
  if (!Number.isInteger(opts.max) || opts.max < 1 || opts.max >= CHROME_STATIC_LIMIT) {
    throw new Error(`--max must be an integer between 1 and ${CHROME_STATIC_LIMIT - 1}`);
  }
  return opts;
}

/**
 * Extract the domain from a domain-only ABP filter line, or return null.
 * Exported so it can be unit-tested.
 */
export function parseFilterLine(line) {
  line = line.trim();
  if (!line.startsWith('||') || line.startsWith('@@')) return null;
  const m = line.match(/^\|\|([a-z0-9.-]+)\^(?:\$(.*))?$/i);
  if (!m) return null;
  const [, domain, options] = m;
  // Allow no options, or only "third-party"/"3p" (we apply thirdParty anyway).
  if (options && !/^(third-party|3p)$/i.test(options)) return null;
  const d = domain.toLowerCase().replace(/\.$/, '');
  return DOMAIN_RE.test(d) ? d : null;
}

/** Remove duplicates and subdomains already covered by a parent entry. */
export function collapseDomains(domains) {
  const set = new Set(domains.map((d) => d.toLowerCase().trim()).filter(Boolean));
  const result = [];
  for (const d of set) {
    const parts = d.split('.');
    let covered = false;
    // Check every parent: a.b.c.com -> b.c.com -> c.com
    for (let i = 1; i < parts.length - 1; i++) {
      if (set.has(parts.slice(i).join('.'))) { covered = true; break; }
    }
    if (!covered) result.push(d);
  }
  return result;
}

/** Turn a list of domains into DNR rules with IDs starting at 1. */
export function toRules(domains) {
  return domains.map((domain, i) => ({
    id: i + 1,
    priority: 1,
    action: { type: 'block' },
    condition: {
      requestDomains: [domain],
      // Only block when the ad domain is loaded by ANOTHER site, so the ad
      // companies' own websites (and e.g. reddit.com itself) are not broken.
      domainType: 'thirdParty',
      excludedResourceTypes: EXCLUDED_RESOURCE_TYPES
    }
  }));
}

async function download(url) {
  console.log(`Downloading ${url} ...`);
  const res = await fetch(url, { headers: { 'User-Agent': 'MyAdBlocker-rule-builder' } });
  if (!res.ok) throw new Error(`HTTP ${res.status} for ${url}`);
  return res.text();
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  // Curated domains always come first so they survive the cap.
  let domains = [...CURATED_DOMAINS];

  if (!opts.offline) {
    const urls = [EASYLIST_URL, ...(opts.privacy ? [EASYPRIVACY_URL] : [])];
    for (const url of urls) {
      const text = await download(url);
      let n = 0;
      for (const line of text.split(/\r?\n/)) {
        const d = parseFilterLine(line);
        if (d) { domains.push(d); n++; }
      }
      console.log(`  ${n} domain-only filters found`);
    }
  }

  domains = collapseDomains(domains);
  if (domains.length > opts.max) {
    console.log(`Capping ${domains.length} domains to ${opts.max}`);
    domains = domains.slice(0, opts.max);
  }

  const rules = toRules(domains);
  // One compact rule per line: readable in diffs, but ~3x smaller than
  // pretty-printed JSON (matters with 29k rules).
  await writeFile(OUT_FILE, '[\n' + rules.map((r) => JSON.stringify(r)).join(',\n') + '\n]\n');
  console.log(`Wrote ${rules.length} rules to ${path.relative(process.cwd(), OUT_FILE)}`);
  console.log('Reload the extension at chrome://extensions to apply the new rules.');
}

// Run only when executed directly (not when imported by validate.js).
if (process.argv[1] && fileURLToPath(import.meta.url) === path.resolve(process.argv[1])) {
  main().catch((err) => {
    console.error(`build-rules failed: ${err.message}`);
    console.error('rules/rules.json was NOT changed.');
    process.exit(1);
  });
}
