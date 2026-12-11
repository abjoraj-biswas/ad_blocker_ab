#!/usr/bin/env node
/**
 * bump-version.mjs: one version number for the extension and both apps.
 *
 *   node scripts/bump-version.mjs                  print the current version
 *   node scripts/bump-version.mjs 1.5.0            change it everywhere
 *   node scripts/bump-version.mjs --check          fail if the files disagree
 *   node scripts/bump-version.mjs --check v1.5.0   ... or aren't this version, or
 *                                                  its notes/changelog are missing
 *
 * The sidebar ("Version 1.5") and --version read APP_VERSION, so they follow.
 */
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const V = '(\\d+\\.\\d+\\.\\d+)';
// [file, text around the version]: each must match exactly once.
const PLACES = [
  ['chrome-extension/manifest.json', `("version": ")${V}(")`],
  ['desktop-shared/platform_base.py', `(APP_VERSION = ")${V}(")`],
  ['desktop-mac/Snip.spec', `('CFBundleShortVersionString': ')${V}(')`],
  ['desktop-mac/Snip.spec', `('CFBundleVersion': ')${V}(')`],
  ['desktop-windows/installer/Snip.iss', `(#define AppVersion ")${V}(")`],
  ['README.md', `(\\*\\*Current version: )${V}(\\*\\*)`],
  ['website/index.html', `(id="hero-version">)${V}(<)`]
];

const file = (rel) => path.join(ROOT, rel);
const die = (msg) => { console.error(`✗ ${msg}`); process.exit(1); };

const found = PLACES.map(([rel, pattern]) => {
  const matches = [...readFileSync(file(rel), 'utf8').matchAll(new RegExp(pattern, 'g'))];
  if (matches.length !== 1) die(`${rel}: expected one match for ${pattern}, found ${matches.length}`);
  return { rel, pattern, version: matches[0][2] };
});
const list = () => found.map((f) => `  ${f.version}  ${f.rel}`).join('\n');
const same = new Set(found.map((f) => f.version)).size === 1;

const [arg, wanted] = process.argv.slice(2);

if (!arg || arg === '--check') {
  if (!same) die(`the versions differ:\n${list()}`);
  const version = found[0].version;
  if (wanted) {
    if (wanted !== `v${version}`) die(`the files say ${version}, not ${wanted}`);
    const notes = `release/RELEASE_NOTES_v${version}.md`;
    if (!existsSync(file(notes))) die(`${notes} is missing`);
    if (!readFileSync(file('CHANGELOG.md'), 'utf8').includes(`## [${version}]`)) die(`CHANGELOG.md has no entry for ${version}`);
  }
  console.log(version);
} else {
  if (!/^\d+\.\d+\.\d+$/.test(arg)) die(`"${arg}" is not a version like 1.5.0`);
  for (const { rel, pattern } of found) {
    const text = readFileSync(file(rel), 'utf8');
    writeFileSync(file(rel), text.replace(new RegExp(pattern), (_, before, old, after) => before + arg + after));
  }
  console.log(`✓ ${arg} (was ${[...new Set(found.map((f) => f.version))].join(' / ')})`);
  console.log(`Next: write release/RELEASE_NOTES_v${arg}.md and add ${arg} to CHANGELOG.md.`);
}
