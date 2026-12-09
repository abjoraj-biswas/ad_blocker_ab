/**
 * YouTube ad handling. Kept in its own file so it is easy to update when
 * YouTube changes its markup: usually only the CONFIG selectors need edits.
 *
 * What it does:
 *  1. Auto-clicks "Skip ad" buttons as soon as they appear.
 *  2. While a video ad plays (the player has the .ad-showing class), it mutes
 *     the video and plays it at 16x, then restores your volume and speed.
 *  3. Hides banner/overlay/feed ads with CSS.
 *
 * Network blocking can't remove YouTube video ads, because they are served
 * from the same domains as the videos themselves.
 */
(() => {
  'use strict';

  if (window.__myAdBlockerYouTube) return;
  window.__myAdBlockerYouTube = true;

  // ------------------------------------------------------------------------
  // CONFIG: update these selectors when YouTube changes its page structure.
  // ------------------------------------------------------------------------
  const CONFIG = {
    // The player element gets this class while an ad is playing.
    adShowingSelector: '#movie_player.ad-showing, .html5-video-player.ad-showing',
    // Skip buttons (old and new variants).
    skipButtons: [
      '.ytp-skip-ad-button',
      '.ytp-ad-skip-button',
      '.ytp-ad-skip-button-modern',
      '.ytp-ad-skip-button-slot button',
      'button.ytp-ad-skip-button-container',
      '.videoAdUiSkipButton'
    ],
    // Overlay "close" buttons on banner ads inside the player.
    overlayCloseButtons: ['.ytp-ad-overlay-close-button', '.ytp-ad-overlay-close-container'],
    // Elements to hide with CSS.
    hideSelectors: [
      '#masthead-ad',
      '#player-ads',
      '#panels > ytd-engagement-panel-section-list-renderer[target-id="engagement-panel-ads"]',
      'ytd-ad-slot-renderer',
      'ytd-in-feed-ad-layout-renderer',
      'ytd-banner-promo-renderer',
      'ytd-promoted-sparkles-web-renderer',
      'ytd-promoted-sparkles-text-search-renderer',
      'ytd-promoted-video-renderer',
      'ytd-display-ad-renderer',
      'ytd-companion-slot-renderer',
      'ytd-action-companion-ad-renderer',
      'ytd-statement-banner-renderer',
      'ytd-video-masthead-ad-v3-renderer',
      'ytd-primetime-promo-renderer',
      'ytd-rich-item-renderer:has(> #content > ytd-ad-slot-renderer)',
      'ytd-search-pyv-renderer',
      '.ytp-ad-overlay-container',
      '.ytp-ad-overlay-slot',
      '.ytp-ad-image-overlay',
      '.ytp-ad-text-overlay',
      '.ytd-merch-shelf-renderer',
      'ytd-merch-shelf-renderer',
      'ytm-promoted-sparkles-web-renderer',
      'ytm-companion-ad-renderer'
    ],
    adPlaybackRate: 16, // how fast to play ads that can't be skipped
    pollMs: 300 // how often to check while an ad is showing
  };

  const STYLE_ID = 'myadblocker-youtube';
  let active = true;
  let pollTimer = null;
  let observer = null;
  // The user's real settings, saved when an ad starts so we can restore them.
  let saved = null;

  function injectStyle() {
    if (document.getElementById(STYLE_ID)) return;
    const style = document.createElement('style');
    style.id = STYLE_ID;
    style.textContent = `${CONFIG.hideSelectors.join(',\n')} { display: none !important; }`;
    (document.head || document.documentElement).appendChild(style);
  }

  function clickFirst(selectors) {
    for (const sel of selectors) {
      const btn = document.querySelector(sel);
      if (btn && btn.offsetParent !== null) {
        btn.click();
        return true;
      }
    }
    return false;
  }

  function getVideo() {
    return document.querySelector('#movie_player video, .html5-video-player video');
  }

  /** One pass: handle the ad if one is showing, restore the video if it ended. */
  function tick() {
    if (!active) return;
    clickFirst(CONFIG.overlayCloseButtons);

    const adShowing = !!document.querySelector(CONFIG.adShowingSelector);
    const video = getVideo();

    if (adShowing) {
      clickFirst(CONFIG.skipButtons);
      if (video) {
        if (!saved) saved = { muted: video.muted, rate: video.playbackRate || 1 };
        video.muted = true;
        if (video.playbackRate !== CONFIG.adPlaybackRate) {
          try {
            video.playbackRate = CONFIG.adPlaybackRate;
          } catch {
            /* some ad formats reject high rates; muting still applies */
          }
        }
      }
      startPolling();
    } else {
      if (saved && video) {
        video.muted = saved.muted;
        video.playbackRate = saved.rate;
      }
      saved = null;
      stopPolling();
    }
  }

  // Poll only while an ad is on screen; the MutationObserver wakes us up.
  function startPolling() {
    if (!pollTimer) pollTimer = setInterval(tick, CONFIG.pollMs);
  }
  function stopPolling() {
    clearInterval(pollTimer);
    pollTimer = null;
  }

  let queued = false;
  function onMutations() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => {
      queued = false;
      tick();
    });
  }

  function start() {
    injectStyle();
    observer = new MutationObserver(onMutations);
    // Watch class changes too, because .ad-showing is toggled on the player.
    observer.observe(document.documentElement, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ['class']
    });
    tick();
  }

  function stop() {
    active = false;
    observer?.disconnect();
    stopPolling();
    document.getElementById(STYLE_ID)?.remove();
    const video = getVideo();
    if (saved && video) {
      video.muted = saved.muted;
      video.playbackRate = saved.rate;
    }
    saved = null;
  }

  start();
  try {
    chrome.runtime.sendMessage({ type: 'getPageState' }, (res) => {
      if (chrome.runtime.lastError) return;
      if (res?.ok && (!res.result.enabled || res.result.paused)) stop();
    });
  } catch {
    /* extension context invalidated */
  }
})();
