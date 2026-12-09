/**
 * Cosmetic filtering: hides ad boxes left behind after network blocking.
 *
 * Runs at document_start in every frame. Hiding is done with an injected
 * <style> element (instead of the manifest "css" key) so it can be removed
 * when protection is OFF or the site is paused.
 *
 * To add a selector, append it to HIDE_SELECTORS below and reload the
 * extension.
 */
(() => {
  'use strict';

  // Avoid double-injection (e.g. if Chrome re-runs the script in a frame).
  if (window.__myAdBlockerCosmetic) return;
  window.__myAdBlockerCosmetic = true;

  const STYLE_ID = 'myadblocker-cosmetic';

  /** Generic selectors for ad containers. Keep them specific to avoid false positives. */
  const HIDE_SELECTORS = [
    // Google AdSense / Ad Manager (GPT)
    'ins.adsbygoogle',
    '[id^="div-gpt-ad"]',
    '[id^="google_ads_iframe"]',
    '[id^="google_ads_frame"]',
    'iframe[src*="googlesyndication.com"]',
    'iframe[src*="doubleclick.net"]',
    '[data-ad-slot]',
    '[data-ad-client]',
    '[data-google-query-id]',
    '[data-ad-unit]',
    '[data-adunit]',
    '[data-ad-placement]',
    'amp-ad',
    'amp-embed[type="taboola"]',
    'amp-embed[type="outbrain"]',
    // Taboola
    '[id^="taboola-"]',
    '.trc_related_container',
    '.trc_rbox_container',
    '.taboola-container',
    '[data-taboola-options]',
    // Outbrain
    '.OUTBRAIN',
    '.ob-widget',
    '.ob-smartfeed-wrapper',
    '[data-widget-id^="AR_"][data-src*="outbrain"]',
    // Other native-ad widgets
    '.rc-widget',
    '[id^="rc_widget"]',
    '.mgid-widget',
    '[id^="mgid_"]',
    '.zergnet-widget',
    '#zergnet',
    // Common ad wrapper names
    '.ad-container',
    '.ad-wrapper',
    '.ad-slot',
    '.ad-banner',
    '.ad-unit',
    '.ad-placeholder',
    '.adsbox',
    '.adbanner',
    '.advertisement',
    '.sponsored-ad',
    '.top-ad',
    '.sidebar-ad',
    '.dfp-ad',
    '.gpt-ad',
    '#ad-banner',
    '#ad-container',
    '#top-ad',
    '#sidebar-ad',
    'div[id^="ad-slot"]',
    'div[class^="adslot"]',
    'div[aria-label="Advertisement"]',
    'div[aria-label="advertisement"]'
  ];

  const CSS = `${HIDE_SELECTORS.join(',\n')} {
  display: none !important;
  visibility: hidden !important;
  height: 0 !important;
  min-height: 0 !important;
}`;

  let active = true;
  let observer = null;
  let scheduled = false;

  /** Insert (or re-insert) our style element. */
  function ensureStyle() {
    if (!active || document.getElementById(STYLE_ID)) return;
    const style = document.createElement('style');
    style.id = STYLE_ID;
    style.textContent = CSS;
    // documentElement exists at document_start even before <head>.
    (document.head || document.documentElement).appendChild(style);
  }

  /**
   * Collapse wrappers whose only content was a now-hidden ad, so pages don't
   * keep big empty gaps. Runs on late-loaded nodes too.
   */
  function collapseEmptyAdParents() {
    scheduled = false;
    if (!active) return;
    ensureStyle();
    const ads = document.querySelectorAll('ins.adsbygoogle, [id^="div-gpt-ad"]');
    for (const ad of ads) {
      const parent = ad.parentElement;
      if (!parent || parent === document.body || parent.dataset.myadblockerCollapsed) continue;
      // Only collapse if the parent has no visible text of its own.
      const text = parent.textContent.replace(/advertisement|sponsored|\s/gi, '');
      if (text.length === 0 && parent.children.length <= 3) {
        parent.style.setProperty('display', 'none', 'important');
        parent.dataset.myadblockerCollapsed = '1';
      }
    }
  }

  /** Debounce DOM-change bursts into one pass per animation frame. */
  function schedule() {
    if (scheduled) return;
    scheduled = true;
    requestAnimationFrame(collapseEmptyAdParents);
  }

  function start() {
    ensureStyle();
    observer = new MutationObserver(schedule);
    observer.observe(document.documentElement, { childList: true, subtree: true });
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', schedule, { once: true });
    } else {
      schedule();
    }
  }

  function stop() {
    active = false;
    if (observer) observer.disconnect();
    document.getElementById(STYLE_ID)?.remove();
    document.querySelectorAll('[data-myadblocker-collapsed]').forEach((el) => {
      el.style.removeProperty('display');
      delete el.dataset.myadblockerCollapsed;
    });
  }

  // Hide immediately (no flash of ads), then undo if we turn out to be
  // disabled or paused on this site.
  start();
  try {
    chrome.runtime.sendMessage({ type: 'getPageState' }, (res) => {
      if (chrome.runtime.lastError) return; // extension reloading; keep defaults
      if (res?.ok && (!res.result.enabled || res.result.paused)) stop();
    });
  } catch {
    /* extension context invalidated; ignore */
  }
})();
