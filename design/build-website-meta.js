#!/usr/bin/env node
/**
 * build-website-meta.js: put the website's address (design/website.json) everywhere it is used.
 *
 *   node design/build-website-meta.js           write it
 *   node design/build-website-meta.js --check   fail if a file has another address (CI)
 *
 * Writes website/robots.txt and website/sitemap.xml, and the address in each place
 * listed in PLACES (each must match exactly once, like scripts/bump-version.mjs).
 */
'use strict';
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..');
const { url } = JSON.parse(fs.readFileSync(path.join(__dirname, 'website.json'), 'utf8'));
if (!/^https:\/\/[^\s"'<>]+\/$/.test(url)) throw new Error(`website.json: "${url}" must be an https address ending in /`);

const U = '(https://[^\\s"\'<>)]+/)';
const PLACES = [ // [file, regex: (before)(address)(after)]
  ['website/index.html', `(<link rel="canonical" href=")${U}(")`],
  ['website/index.html', `(<meta property="og:url" content=")${U}(")`],
  ['website/index.html', `(<meta property="og:image" content=")${U}(images/social\\.png")`],
  ['website/index.html', `(<meta name="twitter:image" content=")${U}(images/social\\.png")`],
  ['README.md', `(\\*\\*Website: <)${U}(>\\*\\*)`],
  ['release/RELEASE_NOTES_v1.5.0.md', `(on the website: <)${U}(>)`],
  ['desktop-shared/platform_base.py', `(WEBSITE_URL = ")${U}(")`],
  ['chrome-extension/options/options.html', `(id="websiteLink" href=")${U}(")`],
];
const GENERATED = {
  'website/robots.txt': `User-agent: *\nAllow: /\n\nSitemap: ${url}sitemap.xml\n`,
  'website/sitemap.xml': `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n  <url><loc>${url}</loc></url>\n</urlset>\n`,
};

const check = process.argv.includes('--check');
let wrong = 0;
for (const [rel, pattern] of PLACES) {
  const file = path.join(ROOT, rel);
  const text = fs.readFileSync(file, 'utf8');
  const matches = [...text.matchAll(new RegExp(pattern, 'g'))];
  if (matches.length !== 1) throw new Error(`${rel}: expected one match for ${pattern}, found ${matches.length}`);
  if (matches[0][2] === url) continue;
  if (check) { console.error(`✗ ${rel}: ${matches[0][2]}`); wrong++; continue; }
  fs.writeFileSync(file, text.replace(new RegExp(pattern), (_, a, _old, b) => a + url + b));
  console.log('updated', rel);
}
for (const [rel, text] of Object.entries(GENERATED)) {
  const file = path.join(ROOT, rel);
  const old = fs.existsSync(file) ? fs.readFileSync(file, 'utf8') : '';
  if (old === text) continue;
  if (check) { console.error(`✗ ${rel} is out of date`); wrong++; continue; }
  fs.writeFileSync(file, text);
  console.log('wrote', rel);
}
if (wrong) { console.error('Run: node design/build-website-meta.js'); process.exit(1); }
console.log(`✓ ${url}`);
