/**
 * Counting and date helpers shared by the background worker and the options
 * page. Pure functions (no chrome API), tested by scripts/test-stats.mjs.
 *
 * History: { "YYYY-MM-DD": { total, youtube } }, by local date. `youtube` is
 * part of `total`. Days without blocked ads have no entry.
 */
export const KEEP_DAYS = 400;
export const STATS_VERSION = 1; // raise it to run the one-time part of planMigration again

const DAY_RE = /^\d{4}-\d\d-\d\d$/;
const two = (n) => String(n).padStart(2, '0');
const isObject = (v) => !!v && typeof v === 'object' && !Array.isArray(v);

// ------------------------------------------------------------------ numbers

/** A whole number >= 0, whatever is stored. */
export function toCount(v) {
  return typeof v === 'number' && Number.isFinite(v) && v > 0 ? Math.floor(v) : 0;
}

const numberFormat = new Intl.NumberFormat();
/** "1,204", or "–" for anything that isn't a count. Never "NaN". */
export function formatCount(v) {
  return typeof v === 'number' && Number.isFinite(v) && v >= 0 ? numberFormat.format(Math.round(v)) : '–';
}

/** Axis label: 500, 1k, 2.5k, 1M. */
export function formatTick(n) {
  if (n >= 1e6) return `${+(n / 1e6).toFixed(1)}M`;
  return n >= 1000 ? `${+(n / 1000).toFixed(1)}k` : String(n);
}

/** Rounded axis values from 0 to at least `max`: 3 or 4 of them. */
export function axisTicks(max) {
  const top = Math.max(2, toCount(max));
  for (let power = 1; ; power *= 10) {
    for (const unit of [1, 2, 5]) {
      const step = unit * power;
      const count = Math.ceil(top / step);
      if (count <= 3) return Array.from({ length: count + 1 }, (_, i) => i * step);
    }
  }
}

// -------------------------------------------------------------------- dates

/** A Date, or null if `v` isn't a usable timestamp (missing, NaN, "soon", 0…). */
export function parseDate(v) {
  // Only ISO strings: JavaScript would read '5' as a day in 2001.
  const usable = typeof v === 'string' ? /^\d{4}-\d\d-\d\d/.test(v) : typeof v === 'number' && v > 0;
  if (!usable) return null;
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? null : d;
}

/** "2 Dec" ("2 Dec 2025" if it wasn't this year, or `withYear`); "" if invalid. */
export function formatDate(v, withYear = false) {
  const d = parseDate(v);
  if (!d) return '';
  const year = withYear || d.getFullYear() !== new Date().getFullYear();
  return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', ...(year && { year: 'numeric' }) });
}

/** The local calendar date, e.g. "2026-12-09". */
export function localDay(d = new Date()) {
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`;
}

/** Local noon of a day: safe to format and to count from when clocks change. */
export function dayToDate(day) {
  const [y, m, d] = day.split('-').map(Number);
  return new Date(y, m - 1, d, 12);
}

export function addDays(day, n) {
  const d = dayToDate(day);
  d.setDate(d.getDate() + n);
  return localDay(d);
}

// ------------------------------------------------------------------ history

/** Drops anything that isn't a valid entry. */
export function cleanHistory(history) {
  const out = {};
  for (const [day, v] of Object.entries(isObject(history) ? history : {})) {
    if (!DAY_RE.test(day) || localDay(dayToDate(day)) !== day) continue;
    const total = toCount(v?.total);
    if (total) out[day] = { total, youtube: Math.min(total, toCount(v.youtube)) };
  }
  return out;
}

/** The history without days older than `keep` days (today is day 1). */
export function pruneHistory(history, today, keep = KEEP_DAYS) {
  const oldest = addDays(today, 1 - keep);
  return Object.fromEntries(Object.entries(history).filter(([day]) => day >= oldest));
}

/** Adds { day: { total, youtube } } counts to the history and prunes it. */
export function addToHistory(history, adds, today) {
  const out = cleanHistory(history);
  for (const [day, a] of Object.entries(adds)) {
    const old = out[day] || { total: 0, youtube: 0 };
    out[day] = { total: old.total + a.total, youtube: old.youtube + a.youtube };
  }
  return pruneHistory(out, today);
}

/**
 * The bars for a period, oldest first: { key, total, youtube, current }.
 * `period` is 7 or 30 (days; key "YYYY-MM-DD") or 12 (months; key "YYYY-MM").
 */
export function groupHistory(history, period, today) {
  const bars = [];
  if (period === 12) {
    const [y, m] = today.split('-').map(Number);
    for (let i = 11; i >= 0; i--) {
      const d = new Date(y, m - 1 - i, 1, 12);
      bars.push({ key: `${d.getFullYear()}-${two(d.getMonth() + 1)}`, total: 0, youtube: 0, current: i === 0 });
    }
  } else {
    for (let i = period - 1; i >= 0; i--) bars.push({ key: addDays(today, -i), total: 0, youtube: 0, current: i === 0 });
  }
  const byKey = new Map(bars.map((b) => [b.key, b]));
  for (const [day, v] of Object.entries(history)) {
    const bar = day <= today && byKey.get(period === 12 ? day.slice(0, 7) : day);
    if (!bar) continue;
    bar.total += v.total;
    bar.youtube += v.youtube;
  }
  return bars;
}

/**
 * Total and daily average of a period. The average counts from the first
 * recorded day, so days before Snip kept a history don't pull it down.
 */
export function summarize(history, period, today) {
  const bars = groupHistory(history, period, today);
  const total = bars.reduce((sum, b) => sum + b.total, 0);
  const start = period === 12 ? `${bars[0].key}-01` : bars[0].key;
  const first = Object.keys(history).sort()[0] || today;
  const from = first > start ? first : start;
  const days = Math.max(1, Math.round((dayToDate(today) - dayToDate(from)) / 864e5) + 1);
  return { total, average: total / days };
}

// ---------------------------------------------------------------- migration

/** The earliest moment we know Snip was in use: stored entries, else now. */
function earliestUse(stored, now) {
  const times = [now.getTime()];
  const add = (d) => { if (d && d <= now) times.push(d.getTime()); };
  add(parseDate(stored.firstUse));
  for (const dates of [stored.allowlistDates, stored.customBlockDates]) {
    if (isObject(dates)) Object.values(dates).forEach((v) => add(parseDate(v)));
  }
  Object.keys(cleanHistory(stored.history)).forEach((day) => add(dayToDate(day)));
  // Counts waiting for the desktop app: { hour: "YYYY-MM-DD HH" } in local time.
  for (const batch of Array.isArray(stored.desktopQueue) ? stored.desktopQueue : []) {
    const m = /^(\d{4})-(\d\d)-(\d\d) (\d\d)$/.exec(batch?.hour);
    if (m) add(new Date(m[1], m[2] - 1, m[3], m[4]));
  }
  return new Date(Math.min(...times)).toISOString();
}

/**
 * What to change in storage so every counter is a number, the history is
 * valid and there is a first-use date. Nothing to do: { set: {}, remove: [] }.
 */
export function planMigration(stored, now = new Date()) {
  const set = {};
  const remove = [];
  for (const key of ['totalBlocked', 'youtubeBlocked']) {
    if (stored[key] !== toCount(stored[key])) set[key] = toCount(stored[key]);
  }
  let history = cleanHistory(stored.history);
  if ('today' in stored) { // v1.1.3 kept only today's count
    const { day, count } = stored.today || {};
    if (!history[day]) history = cleanHistory({ ...history, [day]: { total: count, youtube: 0 } });
    remove.push('today');
  }
  if (JSON.stringify(history) !== JSON.stringify(stored.history)) set.history = history;
  if (!parseDate(stored.firstUse) || stored.statsVersion !== STATS_VERSION) {
    set.firstUse = earliestUse({ ...stored, history }, now);
    set.statsVersion = STATS_VERSION;
  }
  return { set, remove };
}
