/**
 * YouTube: the extension-world half (content/youtube-main.js does the main
 * work by removing ads from YouTube's data before the player sees them).
 *
 * This script:
 *  1. Reads Snip's state (on/off, youtube.com paused) and passes it to
 *     youtube-main.js as <html data-snip-yt="on|off">. Changes from the
 *     popup apply immediately.
 *  2. Backup for any video ad that still gets through: when the player gets
 *     the `ad-showing` class (seen by a MutationObserver on the player, no
 *     timers) it mutes the ad, clicks "Skip" the moment that button exists,
 *     and jumps the ad to its end so unskippable ads end at once. Volume and
 *     speed are restored afterwards; the real video is never touched.
 *  3. Hides overlay, banner, companion, feed, search and Shorts ads with CSS.
 *  4. Counts every blocked or skipped ad in Snip's statistics.
 *
 * WHEN ADS COME BACK after a YouTube update, update CONFIG here and in
 * youtube-main.js.
 */
(() => {
  'use strict';

  if (window.__snipYouTube) return;
  window.__snipYouTube = true;

  // ------------------------------------------------------------------------
  // CONFIG: update these selectors when YouTube changes its page structure.
  // ------------------------------------------------------------------------
  const CONFIG = {
    // Video players (watch page, embeds, Shorts, mobile site).
    players: '.html5-video-player',
    // Classes the player gets while an ad plays.
    adClasses: ['ad-showing', 'ad-interrupting'],
    // Skip buttons, old and current.
    skipButtons: [
      '.ytp-skip-ad-button',
      '.ytp-ad-skip-button',
      '.ytp-ad-skip-button-modern',
      '.ytp-ad-skip-button-slot button',
      'button[id^="skip-button"]',
      '[class*="skip-ad"] button',
      'button[class*="skip-ad"]',
      '.videoAdUiSkipButton'
    ],
    // "Close" buttons of banner ads inside the player.
    overlayCloseButtons: ['.ytp-ad-overlay-close-button', '.ytp-ad-overlay-close-container'],
    // Elements hidden with CSS.
    hideSelectors: [
      // Player overlays and banners
      '.ytp-ad-overlay-container',
      '.ytp-ad-overlay-slot',
      '.ytp-ad-image-overlay',
      '.ytp-ad-text-overlay',
      '.ytp-ad-action-interstitial',
      // Watch page: companion and sidebar ads
      '#player-ads',
      '#masthead-ad',
      'ytd-companion-slot-renderer',
      'ytd-action-companion-ad-renderer',
      'ytd-player-legacy-desktop-watch-ads-renderer',
      '#panels > ytd-engagement-panel-section-list-renderer[target-id="engagement-panel-ads"]',
      'ytd-merch-shelf-renderer',
      'ytd-compact-promoted-video-renderer',
      // Home and feeds
      'ytd-ad-slot-renderer',
      'ytd-in-feed-ad-layout-renderer',
      'ytd-display-ad-renderer',
      'ytd-banner-promo-renderer',
      'ytd-statement-banner-renderer',
      'ytd-video-masthead-ad-v3-renderer',
      'ytd-primetime-promo-renderer',
      'ytd-rich-item-renderer:has(> #content > ytd-ad-slot-renderer)',
      'ytd-rich-section-renderer:has(ytd-statement-banner-renderer)',
      // Search
      'ytd-search-pyv-renderer',
      'ytd-promoted-video-renderer',
      'ytd-promoted-sparkles-web-renderer',
      'ytd-promoted-sparkles-text-search-renderer',
      // Shorts
      'ytd-reel-video-renderer:has(ytd-ad-slot-renderer)',
      'ytd-reel-video-renderer:has(.ytd-ad-slot-renderer)',
      // Mobile site (m.youtube.com)
      'ytm-promoted-sparkles-web-renderer',
      'ytm-companion-ad-renderer',
      'ytm-promoted-video-renderer',
      'ad-slot-renderer'
    ],
    // Sent by youtube-main.js with the number of ads it removed.
    countEvent: 'snip-yt-blocked'
  };

  const STYLE_ID = 'snip-youtube';
  const html = document.documentElement;
  const AD_SELECTOR = CONFIG.adClasses.map((c) => `.${c}`).join(',');

  let active = false;
  let docObserver = null;
  const players = new Map(); // player element -> { observer, ad, listening }

  // ------------------------------------------------------------------------
  // State: on unless protection is off or this site is paused.
  // ------------------------------------------------------------------------

  /** The tab's top-level host (an embed counts as the page it's on). */
  function topHost() {
    try {
      const origins = location.ancestorOrigins;
      const top = origins && origins.length ? origins[origins.length - 1] : location.href;
      return new URL(top).hostname.toLowerCase().replace(/^www\./, '');
    } catch {
      return location.hostname;
    }
  }

  function isOn({ enabled, allowlist }) {
    if (enabled === false) return false;
    const host = topHost();
    return !(allowlist || []).some((d) => host === d || host.endsWith('.' + d));
  }

  function setState(on) {
    html.setAttribute('data-snip-yt', on ? 'on' : 'off');
    if (on && !active) start();
    if (!on && active) stop();
  }

  // ------------------------------------------------------------------------
  // Counting
  // ------------------------------------------------------------------------
  let pendingCount = 0;
  let countTimer = null;
  function count(n) {
    if (!active || !(n > 0)) return;
    pendingCount += n;
    if (!countTimer) {
      countTimer = setTimeout(() => {
        const add = pendingCount;
        pendingCount = 0;
        countTimer = null;
        try {
          chrome.runtime.sendMessage({ type: 'countYouTubeAds', count: add }, () => void chrome.runtime.lastError);
        } catch {
          /* extension was reloaded */
        }
      }, 500);
    }
  }
  document.addEventListener(CONFIG.countEvent, (e) => {
    const n = Number(e.detail);
    if (Number.isInteger(n) && n > 0 && n < 1000) count(n);
  });

  // ------------------------------------------------------------------------
  // CSS
  // ------------------------------------------------------------------------
  function injectStyle() {
    if (document.getElementById(STYLE_ID)) return;
    const style = document.createElement('style');
    style.id = STYLE_ID;
    style.textContent = `${CONFIG.hideSelectors.join(',\n')} { display: none !important; }`;
    (document.head || html).appendChild(style);
  }

  // ------------------------------------------------------------------------
  // Video ads that got through
  // ------------------------------------------------------------------------
  const isVisible = (el) => !!el && (el.offsetParent !== null || el.getClientRects().length > 0);

  function clickFirst(root, selectors) {
    for (const sel of selectors) {
      for (const btn of root.querySelectorAll(sel)) {
        if (isVisible(btn)) {
          btn.click();
          return true;
        }
      }
    }
    return false;
  }

  const adShowing = (player) => player.matches(AD_SELECTOR);

  /** Jump the ad to its end, but only while the player says an ad is showing. */
  function endAd(player, video) {
    if (!adShowing(player)) return;
    const d = video.duration;
    if (Number.isFinite(d) && d > 0 && video.currentTime < d - 0.1) {
      try {
        video.currentTime = d;
      } catch {
        /* not seekable yet: loadedmetadata calls us again */
      }
    }
  }

  function onPlayerChange(player) {
    const state = players.get(player);
    if (!state || !active) return;
    const video = player.querySelector('video');

    if (adShowing(player)) {
      if (!state.ad) {
        // An ad started: remember the user's settings and silence it.
        state.ad = { video, muted: video?.muted, rate: video?.playbackRate || 1, src: null };
        count(1);
      }
      if (video) {
        // The next ad of the same break (ad pod): count it too.
        if (state.ad.src && video.currentSrc && video.currentSrc !== state.ad.src) count(1);
        state.ad.src = video.currentSrc || state.ad.src;
        video.muted = true;
        if (!state.listening) {
          state.listening = true;
          // The duration is only known after the class change.
          video.addEventListener('loadedmetadata', () => onPlayerChange(player));
          video.addEventListener('durationchange', () => onPlayerChange(player));
        }
        endAd(player, video);
      }
      clickFirst(player, CONFIG.skipButtons);
    } else if (state.ad) {
      // The ad is over: give back the user's volume and speed.
      const { video: v, muted, rate } = state.ad;
      state.ad = null;
      if (v) {
        v.muted = !!muted;
        if (v.playbackRate !== rate) v.playbackRate = rate;
      }
    }
    clickFirst(player, CONFIG.overlayCloseButtons);
  }

  function watchPlayer(player) {
    if (players.has(player)) return;
    const observer = new MutationObserver(() => onPlayerChange(player));
    // class: ad-showing toggles; childList: the skip button appears.
    observer.observe(player, { attributes: true, attributeFilter: ['class'], childList: true, subtree: true });
    players.set(player, { observer, ad: null, listening: false });
    onPlayerChange(player);
  }

  function findPlayers() {
    for (const p of document.querySelectorAll(CONFIG.players)) watchPlayer(p);
    for (const p of players.keys()) {
      if (!p.isConnected) {
        players.get(p).observer.disconnect();
        players.delete(p);
      }
    }
  }

  function start() {
    active = true;
    injectStyle();
    // YouTube is a single-page app: players appear (and are replaced) later.
    let queued = false;
    docObserver = new MutationObserver(() => {
      if (queued) return;
      queued = true;
      requestAnimationFrame(() => {
        queued = false;
        if (active) findPlayers();
      });
    });
    docObserver.observe(html, { childList: true, subtree: true });
    findPlayers();
  }

  function stop() {
    active = false;
    docObserver?.disconnect();
    docObserver = null;
    for (const [, state] of players) {
      state.observer.disconnect();
      if (state.ad?.video) {
        state.ad.video.muted = !!state.ad.muted;
        state.ad.video.playbackRate = state.ad.rate;
      }
    }
    players.clear();
    document.getElementById(STYLE_ID)?.remove();
  }

  // ------------------------------------------------------------------------
  // Boot: on by default; the stored state follows within milliseconds.
  // ------------------------------------------------------------------------
  html.setAttribute('data-snip-yt', 'on');
  start();
  try {
    chrome.storage.local.get({ enabled: true, allowlist: [] }, (s) => {
      if (!chrome.runtime.lastError) setState(isOn(s));
    });
    chrome.storage.onChanged.addListener((changes, area) => {
      if (area !== 'local' || !('enabled' in changes || 'allowlist' in changes)) return;
      chrome.storage.local.get({ enabled: true, allowlist: [] }, (s) => setState(isOn(s)));
    });
  } catch {
    /* extension context invalidated (extension reloaded): leave as is */
  }
})();
