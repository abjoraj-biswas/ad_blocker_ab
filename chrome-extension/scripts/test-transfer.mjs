#!/usr/bin/env node
/** Unit tests for lib/release.js and lib/transfer.js:  node scripts/test-transfer.mjs */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { blockedUntil, isNewer, parseRelease, plainNotes, releasePage } from '../lib/release.js';
import { findLoss, isBackup, makeBackup, mergeBackup } from '../lib/transfer.js';

const now = new Date('2026-12-10T12:00:00Z');
const A = 'aaaaaaaa-1111';
const B = 'bbbbbbbb-2222';
const C = 'cccccccc-3333';
const clone = (v) => JSON.parse(JSON.stringify(v));

const OLD = {
  installId: A, enabled: false, allowlist: ['a.com', 'b.com'], customBlock: ['ads.net'],
  allowlistDates: { 'a.com': '2026-11-01T00:00:00.000Z' }, customBlockDates: { 'ads.net': '2026-11-02T00:00:00.000Z' },
  totalBlocked: 1000, youtubeBlocked: 100, firstUse: '2026-10-01T08:00:00.000Z', statsVersion: 1, autoUpdateCheck: false,
  history: { '2026-12-08': { total: 300, youtube: 30 }, '2026-12-09': { total: 200, youtube: 0 } },
  desktopQueue: [{ id: 'batch-0001', hour: '2026-12-09 10', domains: { 'x.com': 2 } }, { id: null, hour: '2026-12-09 11', domains: {} }],
  update: { etag: 'x' }, pendingCheck: {}
};
const FRESH = { installId: B, enabled: true, allowlist: [], customBlock: [], allowlistDates: {}, customBlockDates: {},
  totalBlocked: 3, youtubeBlocked: 1, history: { '2026-12-10': { total: 3, youtube: 1 } }, firstUse: '2026-12-10T11:59:00.000Z' };
const backup = (s, reason = 'move') => clone(makeBackup(s, { reason, extensionVersion: '1.5.0', now }));
const merge = (cur, file, o) => ({ ...clone(cur), ...mergeBackup(clone(cur), file, { now, ...o }) });
const counts = (s) => [s.totalBlocked, s.youtubeBlocked, s.history];

test('versions compare as numbers', () => {
  assert.ok(isNewer('1.10.0', '1.9.2') && isNewer('v2.0.0', '1.99.99') && isNewer('1.5.1', '1.5.0'));
  for (const [a, b] of [['1.5.0', '1.5.0'], ['1.4.9', '1.5.0'], ['1.6.0-beta.1', '1.5.0'], ['pre', '1.0.0'], [null, '1.0.0'], ['1.6', '1.5.0']]) {
    assert.equal(isNewer(a, b), false, `${a} ${b}`);
  }
});

test('release JSON: only published versions, and only our own page', () => {
  const ok = { tag_name: 'v1.6.0', body: '# Hi', assets: [{ name: 'Snip-Chrome-extension-v1.6.0.zip' }, { name: 'SHA256SUMS.txt' }], html_url: 'https://evil' };
  assert.deepEqual(parseRelease(ok), { version: '1.6.0', notes: 'Hi', hasZip: true });
  assert.equal(parseRelease({ ...ok, assets: ok.assets.slice(0, 1) }).hasZip, false);
  assert.equal(parseRelease({ ...ok, assets: undefined }).hasZip, false);
  for (const bad of [null, [], {}, { ...ok, draft: true }, { ...ok, prerelease: true }, { ...ok, tag_name: 'pre' }, { ...ok, tag_name: '1.6.0' }]) {
    assert.equal(parseRelease(bad), null);
  }
  assert.equal(releasePage('1.6.0'), 'https://github.com/abjoraj-biswas/snip/releases/tag/v1.6.0');
  assert.equal(releasePage('../x'), 'https://github.com/abjoraj-biswas/snip/releases');
});

test('rate limits: Retry-After, the reset time, or an hour; never more than a day', () => {
  const at = (h) => blockedUntil((n) => h[n] ?? null, 1_000_000) - 1_000_000;
  assert.equal(at({ 'Retry-After': '120' }), 120_000);
  assert.equal(at({ 'X-RateLimit-Reset': '1600' }), 600_000);
  assert.equal(at({}), 3600_000);
  assert.equal(at({ 'X-RateLimit-Reset': '1' }), 60_000);
  assert.equal(at({ 'Retry-After': '99999999' }), 24 * 3600_000);
});

test('notes are plain text', () => {
  assert.equal(plainNotes('## New\r\n- A **[link](https://evil)**\n<img src=x onerror=alert(1)>\n| a | b |\n|---|---|\n| c | d |\n'),
    'New\n• A link\n\na · b\nc · d');
});

test('a fresh copy gets everything, and its own first counts stay', () => {
  const s = merge(FRESH, backup(OLD), { fresh: true });
  assert.deepEqual([s.allowlist, s.customBlock, s.allowlistDates, s.customBlockDates, s.firstUse, s.enabled, s.autoUpdateCheck],
    [OLD.allowlist, OLD.customBlock, OLD.allowlistDates, OLD.customBlockDates, OLD.firstUse, false, false]);
  assert.deepEqual(counts(s), [1003, 101, { ...OLD.history, '2026-12-10': { total: 3, youtube: 1 } }]);
  assert.deepEqual(s.desktopQueue, [OLD.desktopQueue[0]], 'only batches the app can recognise');
  assert.equal(s.installId, B);
});

test('importing twice, or an older file after a newer one, adds nothing', () => {
  const once = merge(FRESH, backup(OLD), { fresh: true });
  assert.deepEqual(merge(once, backup(OLD)), once);
  const later = { ...OLD, totalBlocked: 1050, history: { ...OLD.history, '2026-12-10': { total: 50, youtube: 0 } } };
  const twice = merge(once, backup(later));
  assert.equal(twice.totalBlocked, 1053);
  assert.equal(twice.history['2026-12-10'].total, 53);
  assert.deepEqual(counts(merge(twice, backup(OLD))), counts(twice));
});

test('a copy\'s own backup changes nothing', () => {
  assert.deepEqual(counts(merge(OLD, backup(OLD))), counts(OLD));
  const grown = { ...OLD, totalBlocked: 1200 };
  assert.equal(merge(grown, backup(OLD)).totalBlocked, 1200);
});

test('going round in a circle counts every ad once', () => {
  const b = merge(FRESH, backup(OLD));          // A → B
  const c = merge({ ...FRESH, installId: C, totalBlocked: 5, youtubeBlocked: 0, history: {} }, backup(b)); // B → C
  assert.equal(c.totalBlocked, 1008);
  assert.equal(merge(c, backup(OLD)).totalBlocked, 1008);  // A → C
  assert.equal(merge(OLD, backup(c)).totalBlocked, 1008);  // C → A
  assert.equal(merge(b, backup(c)).totalBlocked, 1008);    // C → B
});

test('counting goes on normally after an import', () => {
  const s = merge(FRESH, backup(OLD));
  s.totalBlocked += 10;
  s.history['2026-12-10'].total += 10;
  const again = merge(s, backup(OLD));
  assert.deepEqual(counts(again), counts(s));
});

test('merging keeps switches and joins lists; the older date wins', () => {
  const cur = { ...FRESH, allowlist: ['a.com', 'z.com'], allowlistDates: { 'a.com': '2026-12-01T00:00:00.000Z' } };
  const s = merge(cur, backup(OLD));
  assert.equal(s.enabled, true);
  assert.deepEqual(s.allowlist, ['a.com', 'b.com', 'z.com']);
  assert.deepEqual(s.allowlistDates, OLD.allowlistDates);
});

test('broken files are refused or cleaned', () => {
  for (const bad of [null, {}, { kind: 'full-backup' }, { ...backup(OLD), installId: '../x' }, { ...backup(OLD), storage: [] }]) {
    assert.equal(isBackup(bad), false);
    assert.throws(() => mergeBackup(FRESH, bad));
  }
  const junk = backup(OLD);
  Object.assign(junk.storage, { allowlist: ['<b>', 5, 'ok.com'], history: { x: 1 }, totalBlocked: 'NaN', imports: 7, firstUse: 'soon', desktopQueue: 1 });
  const s = merge(FRESH, junk);
  assert.deepEqual([s.allowlist, s.totalBlocked, s.firstUse], [['ok.com'], 3, FRESH.firstUse]);
});

test('after an update: nothing lost, nothing changed', () => {
  assert.deepEqual(findLoss(OLD, backup(OLD), { now }), {});
  const changed = { ...OLD, allowlist: [], totalBlocked: 1001 };
  assert.deepEqual(findLoss(changed, backup(OLD), { now }), {}, 'your own changes are kept');
});

test('after an update: lost data comes back', () => {
  const { allowlist, history, ...rest } = OLD;
  const restored = { ...rest, totalBlocked: 0, ...findLoss({ ...rest, totalBlocked: 0 }, backup(OLD), { now }) };
  assert.deepEqual([restored.allowlist, ...counts(restored)], [allowlist, 1000, 100, history]);
  const reset = { ...OLD, totalBlocked: 0, youtubeBlocked: 0, history: {} };
  assert.deepEqual(findLoss(reset, backup(OLD), { now, statsReset: true }), {});
});
