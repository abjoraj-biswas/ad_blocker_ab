# Snip v1.1.1 (Chrome extension)

**YouTube video ads no longer play at all.**

Before, Snip only muted video ads and played them at 16× once they had started, and you still
had to press *Skip* (its skip-button selectors were out of date). Now the ads are removed from
YouTube's data before the player sees them, the way uBlock Origin does it.

## What's new
- **Ads removed from the player data** (`content/youtube-main.js`, new): runs in YouTube's own
  page before its code and deletes the ad fields (`adPlacements`, `adSlots`, `playerAds`, …)
  from the first page data, `JSON.parse`, `fetch` and `XMLHttpRequest` responses of the player,
  watch, browse, Shorts and search APIs. Feed, sidebar, search and Shorts ads are removed the
  same way. The video, its details and captions are never touched.
- **Backup** (`content/youtube.js`, rewritten): if an ad still gets through, it's muted, *Skip*
  is clicked the moment it exists (current selectors), and the ad jumps to its end. Your volume
  and speed are restored. Overlay, banner, companion, feed, search and Shorts ads are hidden.
  No more timers: a MutationObserver on the player reacts immediately.
- **Network rules for YouTube** (`rules/youtube.json`, new ruleset): YouTube's ad and ad-tracking
  endpoints are blocked. Video playback and the YouTube API are never blocked.
- **Counted:** removed and skipped ads appear in the popup, the toolbar badge and the desktop
  app's statistics.
- Works in embedded YouTube players (`youtube-nocookie.com`) too.
- Protection **off** or youtube.com **paused** leaves YouTube completely alone.

## Tested
On the real youtube.com (Chromium with the extension, five popular music videos, a long video,
the home page and a search page): YouTube sent ads every time; with Snip on the player never
showed one, every video played, and no feed or search ad was visible. With Snip off or
youtube.com paused, the ad data reached the player unchanged.

## Known limitations
- YouTube changes its code often, so ads may come back after a YouTube update. The field names,
  endpoints and selectors are in the `CONFIG` blocks at the top of `content/youtube-main.js` and
  `content/youtube.js`.
- When an ad isn't watched, YouTube's server sometimes holds the video back for about as long as
  the ad would have run (a black player with a spinner, then the video starts with no ad). In
  testing: 7–35 s on some videos, 0–2 s on others. This happens on YouTube's server and can't be
  removed by an extension.

## Update
`chrome://extensions` → press ↻ on Snip's card, then reload any open YouTube tabs.
The desktop apps are unchanged (still 1.1.0).
