/**
 * Reading Snip's releases on GitHub: pure functions (no chrome API), tested by
 * scripts/test-transfer.mjs. The desktop app has the same rules in updater.py.
 */
export const REPO = 'abjoraj-biswas/snip';
export const LATEST_URL = `https://api.github.com/repos/${REPO}/releases/latest`;
export const RELEASES_PAGE = `https://github.com/${REPO}/releases`;
export const DAY_MS = 24 * 3600_000;

// Chrome versions are plain numbers, so prereleases ("1.6.0-beta.1") don't match.
const VERSION_RE = /^v?(0|[1-9]\d{0,8})\.(0|[1-9]\d{0,8})\.(0|[1-9]\d{0,8})$/;

/** [1, 10, 0] for "1.10.0" or "v1.10.0", null for anything else. */
export function parseVersion(text) {
  const m = typeof text === 'string' && VERSION_RE.exec(text);
  return m ? m.slice(1).map(Number) : null;
}

/** Is `a` a newer version than `b`? By number: 1.10.0 is newer than 1.9.2. */
export function isNewer(a, b) {
  const x = parseVersion(a);
  const y = parseVersion(b);
  if (!x || !y) return false;
  const i = x.findIndex((n, j) => n !== y[j]);
  return i >= 0 && x[i] > y[i];
}

/** The page of a release. Built here, never taken from an answer. */
export const releasePage = (version) => (parseVersion(version) ? `${RELEASES_PAGE}/tag/v${version}` : RELEASES_PAGE);

/** { version, notes, hasZip } from the API's answer; null for drafts, prereleases and nonsense. */
export function parseRelease(data) {
  if (!data || typeof data !== 'object' || data.draft || data.prerelease) return null;
  if (!parseVersion(data.tag_name) || data.tag_name[0] !== 'v') return null;
  const version = data.tag_name.slice(1);
  const names = (Array.isArray(data.assets) ? data.assets : []).map((a) => a?.name);
  return {
    version,
    notes: typeof data.body === 'string' ? plainNotes(data.body) : '',
    hasZip: names.includes(`Snip-Chrome-extension-v${version}.zip`) && names.includes('SHA256SUMS.txt')
  };
}

/** When to ask GitHub again after a "too many requests" answer (a time in ms). */
export function blockedUntil(getHeader, now) {
  const number = (name) => {
    const v = getHeader(name);
    return v === null || v === '' || !Number.isFinite(Number(v)) ? null : Number(v);
  };
  const after = number('Retry-After');
  const reset = number('X-RateLimit-Reset');
  let until = after !== null ? now + after * 1000 : reset !== null ? reset * 1000 : now + 3600_000;
  if (until <= now) until = now + 60_000;
  return Math.min(until, now + DAY_MS);
}

/** Release notes as plain text: no HTML, pictures, tables or link addresses. */
export function plainNotes(markdown) {
  return markdown.replaceAll('\r\n', '\n')
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/!\[[^\]]*\]\([^)]*\)/g, '')
    .replace(/<\/?[A-Za-z][^>]*>/g, '')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .split('\n')
    .filter((line) => !/^\s*(```|\|?\s*:?-{3,})/.test(line))
    .map((line) => {
      let s = line.trimEnd().replace(/^#{1,6}\s+/, '').replace(/^(\s*)[-*+]\s+/, '$1• ');
      if (s.startsWith('|')) s = s.split('|').map((c) => c.trim()).filter(Boolean).join(' · ');
      return s.replace(/\*\*|__|`/g, '').replace(/(?<!\w)\*([^*\n]+)\*(?!\w)/g, '$1');
    })
    .join('\n').replace(/\n{3,}/g, '\n\n').trim();
}
