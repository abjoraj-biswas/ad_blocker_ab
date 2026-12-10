/**
 * Moving Snip's data between copies of the extension: full backups, and
 * merging one without losing or double-counting anything. Pure functions (no
 * chrome API), tested by scripts/test-transfer.mjs.
 *
 * Counting each ad once: every installed copy has an `installId`, and counts
 * belong to the copy that made them. `imports` holds the counts that came from
 * other copies: { installId: { total, youtube, days } }; what is left of the
 * totals is this copy's own. Merging takes the larger number per copy (and per
 * day), so the same backup can be read twice, or an older one after a newer
 * one. (stats.py in the desktop app does the same with its `origin`.)
 */
import { cleanHistory, localDay, parseDate, pruneHistory, STATS_VERSION, toCount } from './stats.js';

export const BACKUP_KIND = 'full-backup';
const ID_RE = /^[A-Za-z0-9-]{8,64}$/;
const DOMAIN_RE = /^(?=.{1,253}$)(?!-)[a-z0-9-]{1,63}(?:\.[a-z0-9-]{1,63})+$/;
const LISTS = { allowlist: 'allowlistDates', customBlock: 'customBlockDates' };
// Only about the moment, or about this copy. Everything else is backed up, so
// data added by a later version is too.
const NOT_KEPT = new Set(['installId', 'update', 'updateLater', 'updateNote', 'pendingCheck', 'newCopy', 'desktopBridge']);

const isObject = (v) => !!v && typeof v === 'object' && !Array.isArray(v);

/** Everything in chrome.storage.local, as a file or for the desktop app. */
export function makeBackup(storage, { reason, extensionVersion, now = new Date() }) {
  const data = Object.fromEntries(Object.entries(storage).filter(([k]) => !NOT_KEPT.has(k)));
  return { app: 'Snip', kind: BACKUP_KIND, version: 2, reason, extensionVersion,
    savedAt: now.toISOString(), installId: storage.installId, storage: data };
}

export function isBackup(data) {
  return isObject(data) && data.kind === BACKUP_KIND && ID_RE.test(data.installId) && isObject(data.storage);
}

// ------------------------------------------------------------------- counts

function cleanPart(v) {
  const total = toCount(v?.total);
  return { total, youtube: Math.min(total, toCount(v?.youtube)), days: cleanHistory(v?.days) };
}

/** Counts per copy: the imported ones, and the rest is `id`'s own. */
function parts(storage, id) {
  const out = {};
  for (const [k, v] of Object.entries(isObject(storage.imports) ? storage.imports : {})) {
    if (ID_RE.test(k) && k !== id) out[k] = cleanPart(v);
  }
  const others = Object.values(out);
  const rest = (n, pick) => Math.max(0, others.reduce((left, p) => left - pick(p), n));
  const days = {};
  for (const [day, v] of Object.entries(cleanHistory(storage.history))) {
    days[day] = { total: rest(v.total, (p) => p.days[day]?.total || 0), youtube: rest(v.youtube, (p) => p.days[day]?.youtube || 0) };
  }
  out[id] = cleanPart({ total: rest(toCount(storage.totalBlocked), (p) => p.total),
    youtube: rest(toCount(storage.youtubeBlocked), (p) => p.youtube), days });
  return out;
}

function larger(a, b) {
  if (!a || !b) return a || b;
  const days = { ...a.days };
  for (const [day, v] of Object.entries(b.days)) {
    const d = days[day] || { total: 0, youtube: 0 };
    days[day] = { total: Math.max(d.total, v.total), youtube: Math.max(d.youtube, v.youtube) };
  }
  return { total: Math.max(a.total, b.total), youtube: Math.max(a.youtube, b.youtube), days };
}

function mergeCounts(current, backup, today) {
  const mine = parts(current, current.installId);
  for (const [id, part] of Object.entries(parts(backup.storage, backup.installId))) mine[id] = larger(mine[id], part);
  const history = {};
  for (const p of Object.values(mine)) {
    p.days = pruneHistory(p.days, today);
    for (const [day, v] of Object.entries(p.days)) {
      const d = history[day] || { total: 0, youtube: 0 };
      history[day] = { total: d.total + v.total, youtube: d.youtube + v.youtube };
    }
  }
  const sum = (key) => Object.values(mine).reduce((n, p) => n + p[key], 0);
  const { [current.installId]: _own, ...imports } = mine;
  return { totalBlocked: sum('total'), youtubeBlocked: sum('youtube'), history, imports };
}

// ---------------------------------------------------------------- everything

/**
 * What to store so that `current` also has everything from `backup`. Lists are
 * joined (the older date wins), counts are merged as described above.
 * `fresh`: this copy was just installed, so it also takes over the switches.
 */
export function mergeBackup(current, backup, { fresh = false, now = new Date() } = {}) {
  if (!isBackup(backup)) throw new Error('This isn\'t a Snip data file');
  if (!ID_RE.test(current.installId)) throw new Error('Snip isn\'t ready yet. Try again in a moment.');
  const from = backup.storage;
  const set = mergeCounts(current, backup, localDay(now));

  for (const [key, datesKey] of Object.entries(LISTS)) {
    const lists = [current[key], from[key]].map((l) => (Array.isArray(l) ? l : []));
    set[key] = [...new Set(lists.flat().filter((d) => typeof d === 'string' && DOMAIN_RE.test(d)))].sort();
    set[datesKey] = {};
    for (const d of set[key]) {
      const dates = [current[datesKey]?.[d], from[datesKey]?.[d]].map(parseDate).filter(Boolean);
      if (dates.length) set[datesKey][d] = new Date(Math.min(...dates)).toISOString();
    }
  }

  const first = [current.firstUse, from.firstUse].map(parseDate).filter((d) => d && d <= now);
  set.firstUse = new Date(Math.min(now, ...first)).toISOString();
  set.statsVersion = STATS_VERSION;

  // Counts still waiting for the desktop app. Only batches with an id: the app
  // knows those, so it never counts one twice.
  const queue = Array.isArray(current.desktopQueue) ? current.desktopQueue : [];
  const known = new Set(queue.map((b) => b?.id));
  const waiting = (Array.isArray(from.desktopQueue) ? from.desktopQueue : [])
    .filter((b) => typeof b?.id === 'string' && ID_RE.test(b.id) && !known.has(b.id)
      && /^\d{4}-\d\d-\d\d \d\d$/.test(b.hour) && isObject(b.domains));
  set.desktopQueue = [...waiting, ...queue];

  if (fresh) {
    for (const key of ['enabled', 'autoUpdateCheck']) if (typeof from[key] === 'boolean') set[key] = from[key];
  }
  return set;
}

/**
 * After an update: what has to be put back because it's missing. Nothing lost:
 * {}. Lists and switches only when they are gone completely, because you may
 * have changed them since. `statsReset`: you reset the counters since.
 */
export function findLoss(current, backup, { statsReset = false, now = new Date() } = {}) {
  const set = {};
  for (const key of Object.keys(backup.storage)) if (!(key in current) && !NOT_KEPT.has(key)) set[key] = backup.storage[key];
  const before = { totalBlocked: 0, youtubeBlocked: 0, ...backup.storage };
  const lower = ['totalBlocked', 'youtubeBlocked'].some((k) => toCount(current[k]) < toCount(before[k]))
    || Object.keys(pruneHistory(cleanHistory(before.history), localDay(now))).some((day) => !current.history?.[day]);
  if (lower && !statsReset) Object.assign(set, mergeCounts(current, backup, localDay(now)));
  return set;
}
