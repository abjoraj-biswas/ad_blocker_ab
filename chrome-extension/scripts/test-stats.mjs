#!/usr/bin/env node
/**
 * Unit tests of lib/stats.js: dates, history, migration, number formatting.
 *
 *   node scripts/test-stats.mjs
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  addDays, addToHistory, axisTicks, cleanHistory, dayToDate, formatCount, formatDate, formatTick,
  groupHistory, KEEP_DAYS, localDay, planMigration, pruneHistory, summarize, toCount
} from '../lib/stats.js';

/** Runs `fn` in several time zones (Node re-reads TZ when it is assigned). */
function inZones(fn) {
  const before = process.env.TZ;
  for (const tz of ['Asia/Kolkata', 'America/New_York', 'Pacific/Auckland', 'America/Sao_Paulo', 'UTC']) {
    process.env.TZ = tz;
    fn(tz);
  }
  if (before === undefined) delete process.env.TZ;
  else process.env.TZ = before;
}
const BAD = [undefined, null, NaN, Infinity, -Infinity, -1, '5', '', 'abc', {}, [], true, new Date(NaN)];

test('a day starts at local midnight', () => inZones((tz) => {
  assert.equal(localDay(new Date(2026, 11, 9, 23, 59, 59, 999)), '2026-12-09', tz);
  assert.equal(localDay(new Date(2026, 11, 10, 0, 0, 0, 0)), '2026-12-10', tz);
  assert.equal(localDay(new Date(2027, 0, 1, 0, 0, 0)), '2027-01-01', tz);
}));

test('local date, not UTC date', () => {
  const before = process.env.TZ;
  process.env.TZ = 'Asia/Kolkata';
  assert.equal(localDay(new Date('2026-12-09T18:29:59Z')), '2026-12-09');
  assert.equal(localDay(new Date('2026-12-09T18:30:00Z')), '2026-12-10');
  if (before === undefined) delete process.env.TZ; else process.env.TZ = before;
});

test('counting days works across clock changes, months and leap years', () => inZones((tz) => {
  let day = '2023-12-25';
  const seen = new Set();
  for (let i = 0; i < 1200; i++) { seen.add(day); day = addDays(day, 1); }
  assert.equal(seen.size, 1200, tz);
  assert.equal(addDays('2023-12-25', 1200), day, tz);
  assert.equal(addDays(day, -1200), '2023-12-25', tz);
  assert.equal(addDays('2028-02-28', 1), '2028-02-29', tz);
  assert.equal(localDay(dayToDate('2026-03-08')), '2026-03-08', tz);
}));

test('counts are added to their own day', () => {
  let h = addToHistory({}, { '2026-12-09': { total: 5, youtube: 2 } }, '2026-12-09');
  h = addToHistory(h, { '2026-12-09': { total: 1, youtube: 0 }, '2026-12-10': { total: 3, youtube: 3 } }, '2026-12-10');
  assert.deepEqual(h, { '2026-12-09': { total: 6, youtube: 2 }, '2026-12-10': { total: 3, youtube: 3 } });
});

test('400 days are kept, older ones pruned', () => inZones((tz) => {
  const today = '2026-12-09';
  const h = {};
  for (let i = 0; i < 450; i++) h[addDays(today, -i)] = { total: 1, youtube: 0 };
  const kept = Object.keys(pruneHistory(h, today)).sort();
  assert.equal(kept.length, KEEP_DAYS, tz);
  assert.equal(kept[0], addDays(today, -399), tz);
  assert.equal(kept.at(-1), today, tz);
  assert.equal(Object.keys(addToHistory(h, { [today]: { total: 1, youtube: 0 } }, today)).length, KEEP_DAYS, tz);
}));

test('7 and 30 days: one bar per day, today last', () => inZones((tz) => {
  const h = { '2026-12-09': { total: 9, youtube: 1 }, '2026-12-03': { total: 3, youtube: 0 }, '2026-12-02': { total: 100, youtube: 0 } };
  const week = groupHistory(h, 7, '2026-12-09');
  assert.deepEqual(week.map((b) => b.total), [3, 0, 0, 0, 0, 0, 9], tz);
  assert.deepEqual(week.at(-1), { key: '2026-12-09', total: 9, youtube: 1, current: true });
  const month = groupHistory(h, 30, '2026-12-09');
  assert.equal(month.length, 30);
  assert.equal(month[0].key, '2026-11-10');
  assert.equal(month.filter((b) => b.current).length, 1);
}));

test('12 months: grouped by calendar month, also from the 31st', () => inZones((tz) => {
  const h = {
    '2026-03-31': { total: 1, youtube: 1 }, '2026-03-01': { total: 2, youtube: 0 }, '2026-02-28': { total: 4, youtube: 0 },
    '2025-04-01': { total: 8, youtube: 0 }, '2025-03-31': { total: 1000, youtube: 0 }, '2026-04-01': { total: 1000, youtube: 0 }
  };
  const bars = groupHistory(h, 12, '2026-03-31');
  assert.deepEqual(bars.map((b) => b.key), ['2025-04', '2025-05', '2025-06', '2025-07', '2025-08', '2025-09', '2025-10',
    '2025-11', '2025-12', '2026-01', '2026-02', '2026-03'], tz);
  assert.deepEqual(bars.map((b) => b.total), [8, 0, 0, 0, 0, 0, 0, 0, 0, 0, 4, 3], tz);
  assert.equal(bars.at(-1).youtube, 1);
}));

test('total and daily average', () => inZones((tz) => {
  const h = {};
  for (let i = 0; i < 400; i++) h[addDays('2026-12-09', -i)] = { total: 10, youtube: 0 };
  for (const period of [7, 30, 12]) assert.equal(summarize(h, period, '2026-12-09').average, 10, `${tz} ${period}`);
  assert.equal(summarize(h, 7, '2026-12-09').total, 70);
  // Recording began two days ago (nothing yesterday): 3 days, not 7.
  assert.deepEqual(summarize({ '2026-12-07': { total: 6, youtube: 0 }, '2026-12-09': { total: 3, youtube: 0 } }, 7, '2026-12-09'),
    { total: 9, average: 3 });
  assert.deepEqual(summarize({}, 7, '2026-12-09'), { total: 0, average: 0 });
}));

test('never NaN', () => {
  for (const v of BAD) {
    assert.equal(formatCount(v), '–', String(v));
    assert.equal(toCount(v), 0, String(v));
  }
  assert.equal(formatCount(0), '0');
  assert.equal(formatCount(1204.4), new Intl.NumberFormat().format(1204));
});

test('never Invalid Date', () => {
  for (const v of [undefined, null, NaN, 0, -5, '', 'soon', {}, true, 8.7e15]) assert.equal(formatDate(v, true), '', String(v));
  assert.equal(formatDate('2025-12-02T12:00:00Z'), '2 Dec 2025');
  assert.equal(formatDate(Date.UTC(2026, 11, 9, 12), true), '9 Dec 2026');
});

test('axis: 3 or 4 round values that cover the maximum', () => {
  for (let max = 0; max < 30000; max++) {
    const t = axisTicks(max);
    assert.ok(t.length >= 3 && t.length <= 4 && t[0] === 0 && t.at(-1) >= max && t.every(Number.isInteger), `${max}: ${t}`);
  }
  assert.deepEqual(axisTicks(2418).map(formatTick), ['0', '1k', '2k', '3k']);
  assert.deepEqual(axisTicks(NaN), [0, 1, 2]);
  assert.equal(formatTick(1500000), '1.5M');
});

test('broken history entries are dropped', () => {
  assert.deepEqual(cleanHistory({
    '2026-12-09': { total: 5, youtube: 9 }, '2026-12-08': { total: NaN }, '2026-12-07': null, '2026-13-40': { total: 1 },
    undefined: { total: 1 }, '2026-12-06': { total: 4 }
  }), { '2026-12-09': { total: 5, youtube: 5 }, '2026-12-06': { total: 4, youtube: 0 } });
  for (const v of BAD) assert.deepEqual(cleanHistory(v), {});
});

const NOW = new Date(2026, 11, 9, 15);
const migrate = (stored) => {
  const { set, remove } = planMigration(stored, NOW);
  const next = { ...stored, ...set };
  remove.forEach((k) => delete next[k]);
  return next;
};

test('migration: an install from before the counters', () => {
  const next = migrate({ enabled: true, allowlist: ['a.com'], customBlock: [], totalBlocked: 18342 });
  assert.equal(next.totalBlocked, 18342);
  assert.equal(next.youtubeBlocked, 0);
  assert.deepEqual(next.history, {});
  assert.equal(next.firstUse, NOW.toISOString());
  assert.deepEqual(planMigration(next, new Date(2027, 5, 1)), { set: {}, remove: [] }, 'runs once');
});

test('migration: first use is the earliest date we know', () => {
  const stored = {
    firstUse: '2026-12-09T08:00:00.000Z',
    allowlistDates: { 'a.com': '2026-12-01T10:00:00.000Z', 'b.com': 'soon', 'c.com': '2031-01-01T00:00:00.000Z' },
    desktopQueue: [{ hour: '2026-11-20 09' }, { hour: 'x' }, null]
  };
  assert.equal(migrate(stored).firstUse, new Date(2026, 10, 20, 9).toISOString());
  assert.equal(migrate({ ...stored, desktopQueue: undefined }).firstUse, '2026-12-01T10:00:00.000Z');
});

test('migration: today\'s count from 1.1.3 becomes the first day of the history', () => {
  const next = migrate({ totalBlocked: 50, youtubeBlocked: 3, today: { day: '2026-12-09', count: 12 }, firstUse: NOW.toISOString() });
  assert.deepEqual(next.history, { '2026-12-09': { total: 12, youtube: 0 } });
  assert.equal('today' in next, false);
  assert.deepEqual(migrate({ today: { day: '', count: 0 } }).history, {});
  assert.deepEqual(migrate({ today: null }).history, {});
});

test('migration: broken values are repaired', () => {
  for (const v of BAD) {
    const next = migrate({ totalBlocked: v, youtubeBlocked: v, history: v, firstUse: v, allowlistDates: v, desktopQueue: v, statsVersion: 1 });
    assert.equal(next.totalBlocked, 0);
    assert.equal(next.youtubeBlocked, 0);
    assert.deepEqual(next.history, {});
    assert.equal(next.firstUse, NOW.toISOString(), String(v));
  }
});
