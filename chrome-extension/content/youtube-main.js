/**
 * YouTube ad removal, in the page's own JavaScript world ("world": "MAIN").
 *
 * Video ads never play because the player never hears about them: the ad
 * fields are deleted from YouTube's data before the player reads it.
 * The data can arrive four ways, and each is covered:
 *   1. inline in the page: window.ytInitialPlayerResponse / ytInitialData
 *      (trapped with a property setter),
 *   2. JSON.parse (wrapped; only objects that look like YouTube data are
 *      inspected),
 *   3. fetch() and Response.prototype.json/text, for the /youtubei/v1/...
 *      endpoints in CONFIG,
 *   4. XMLHttpRequest, for the same endpoints.
 *
 * Only the keys in CONFIG are deleted. streamingData, videoDetails and
 * captions are never entered, so playback can't break; on any error the
 * original data is used unchanged.
 *
 * On/off: this world can't use chrome.storage, so content/youtube.js (the
 * extension's own world) writes Snip's state to
 * <html data-snip-yt="on|off">. Missing means on (blocking is the default).
 *
 * WHEN ADS COME BACK after a YouTube update, look at what changed in the
 * player data (DevTools: ytInitialPlayerResponse) and update CONFIG.
 */
(() => {
  'use strict';

  const FLAG = '__snipYouTubeMain';
  if (window[FLAG]) return;
  Object.defineProperty(window, FLAG, { value: true });

  // ------------------------------------------------------------------------
  // CONFIG: update these when YouTube changes its data.
  // ------------------------------------------------------------------------
  const CONFIG = {
    // Keys deleted wherever they appear (video ads and their bookkeeping).
    adKeys: [
      'adPlacements',
      'adSlots',
      'playerAds',
      'adBreakHeartbeatParams',
      'adPlacementRenderer',
      'adBreakParams',
      'adInferredBlockingStatus'
    ],
    // Feed / sidebar / search / Shorts ad items. An array element containing
    // one of these (up to 3 levels deep) is removed from its list; anywhere
    // else the key itself is deleted.
    adRenderers: [
      'adSlotRenderer',
      'promotedSparklesWebRenderer',
      'promotedSparklesTextSearchRenderer',
      'displayAdRenderer',
      'inFeedAdLayoutRenderer',
      'searchPyvRenderer',
      'promotedVideoRenderer',
      'compactPromotedVideoRenderer',
      'statementBannerRenderer',
      'bannerPromoRenderer',
      'actionCompanionAdRenderer',
      'videoMastheadAdV3Renderer',
      'merchandiseShelfRenderer', // the product shelf under music videos
      'adActionInterstitialRenderer'
    ],
    // Never entered: the video itself.
    protectedKeys: ['streamingData', 'videoDetails', 'captions', 'storyboards', 'microformat'],
    // Network responses that are cleaned.
    endpoints: /\/youtubei\/v1\/(player|next|browse|reel\/reel_item_watch|reel|search|get_watch)(\?|$|\/)/,
    // Global variables YouTube assigns its first-page data to.
    initialGlobals: ['ytInitialPlayerResponse', 'ytInitialData'],
    // Event the extension's own world listens to, to count blocked ads.
    countEvent: 'snip-yt-blocked'
  };

  const AD_KEYS = new Set(CONFIG.adKeys);
  const AD_RENDERERS = new Set(CONFIG.adRenderers);
  const PROTECTED = new Set(CONFIG.protectedKeys);
  // Fast pre-check on raw text: no ad key at all -> nothing to parse.
  const AD_TEXT_RE = new RegExp(`"(${[...AD_KEYS, ...AD_RENDERERS].join('|')})"`);
  // Top-level keys that mark an object as YouTube API data (for JSON.parse).
  const YT_DATA_KEYS = ['responseContext', 'playerResponse', 'adPlacements', 'playerAds', 'adSlots'];

  const html = document.documentElement;
  const enabled = () => html?.getAttribute('data-snip-yt') !== 'off';

  // ------------------------------------------------------------------------
  // Pruning
  // ------------------------------------------------------------------------

  /** Does this array element hold an ad renderer within its first levels? */
  function isAdItem(node, depth = 0) {
    if (!node || typeof node !== 'object' || Array.isArray(node) || depth > 2) return false;
    for (const k in node) {
      if (AD_RENDERERS.has(k)) return true;
      if (!PROTECTED.has(k) && isAdItem(node[k], depth + 1)) return true;
    }
    return false;
  }

  /**
   * Delete ad fields in place. Returns how many ads were removed
   * (each ad placement / player ad / feed item counts as one).
   */
  function prune(node, depth = 0) {
    if (!node || typeof node !== 'object' || depth > 60) return 0;
    let removed = 0;
    if (Array.isArray(node)) {
      for (let i = node.length - 1; i >= 0; i--) {
        const el = node[i];
        if (el && typeof el === 'object' && isAdItem(el)) {
          node.splice(i, 1);
          removed++;
        } else {
          removed += prune(el, depth + 1);
        }
      }
      return removed;
    }
    let videoAds = 0; // one ad break can appear in adPlacements, adSlots and playerAds
    for (const k of Object.keys(node)) {
      if (PROTECTED.has(k)) continue;
      const v = node[k];
      if (AD_KEYS.has(k)) {
        if (k === 'adPlacements' || k === 'adSlots' || k === 'playerAds') {
          videoAds = Math.max(videoAds, Array.isArray(v) ? v.length : 1);
        }
        delete node[k];
      } else if (AD_RENDERERS.has(k)) {
        removed++;
        delete node[k];
      } else if (v && typeof v === 'object') {
        removed += prune(v, depth + 1);
      }
    }
    removed += videoAds;
    return removed;
  }

  function report(n) {
    if (n > 0) {
      try {
        document.dispatchEvent(new CustomEvent(CONFIG.countEvent, { detail: n }));
      } catch {
        /* counting is optional */
      }
    }
  }

  /** Clean an object in place; never throws. */
  function cleanObject(obj) {
    if (!enabled() || !obj || typeof obj !== 'object') return obj;
    try {
      report(prune(obj));
    } catch {
      /* keep whatever we have; playback matters more than one ad */
    }
    return obj;
  }

  /** Clean JSON text; returns the original text on any problem. */
  function cleanText(text) {
    if (!enabled() || typeof text !== 'string' || !AD_TEXT_RE.test(text)) return text;
    try {
      const obj = parse(text);
      const n = prune(obj);
      if (!n) return text;
      report(n);
      return stringify(obj);
    } catch {
      return text;
    }
  }

  const looksLikeYouTubeData = (obj) =>
    obj && typeof obj === 'object' && !Array.isArray(obj) && YT_DATA_KEYS.some((k) => k in obj);

  const urlOf = (input) => {
    try {
      if (typeof input === 'string') return input;
      if (input instanceof Request) return input.url;
      return String(input?.href ?? input ?? '');
    } catch {
      return '';
    }
  };
  const isAdEndpoint = (url) => CONFIG.endpoints.test(url);

  // ------------------------------------------------------------------------
  // Native-looking wrappers: same name, length and toString as the original.
  // ------------------------------------------------------------------------
  const originals = new WeakMap(); // wrapper -> original
  const fnToString = Function.prototype.toString;
  const toStringProxy = new Proxy(fnToString, {
    apply(target, thisArg, args) {
      return Reflect.apply(target, originals.get(thisArg) || thisArg, args);
    }
  });
  originals.set(toStringProxy, fnToString);
  try {
    Object.defineProperty(Function.prototype, 'toString', {
      ...Object.getOwnPropertyDescriptor(Function.prototype, 'toString'),
      value: toStringProxy
    });
  } catch {
    /* fine: only cosmetic */
  }

  /** Replace obj[name] (a function) with a Proxy that calls `apply`. */
  function wrapMethod(obj, name, apply) {
    const desc = Object.getOwnPropertyDescriptor(obj, name);
    if (!desc || typeof desc.value !== 'function') return;
    const original = desc.value;
    const wrapper = new Proxy(original, { apply: (t, self, args) => apply(t, self, args) });
    originals.set(wrapper, original);
    Object.defineProperty(obj, name, { ...desc, value: wrapper });
  }

  /** Replace a getter on obj (e.g. XMLHttpRequest.prototype.responseText). */
  function wrapGetter(obj, name, apply) {
    const desc = Object.getOwnPropertyDescriptor(obj, name);
    if (!desc || typeof desc.get !== 'function') return;
    const original = desc.get;
    const wrapper = new Proxy(original, { apply: (t, self, args) => apply(t, self, args) });
    originals.set(wrapper, original);
    Object.defineProperty(obj, name, { ...desc, get: wrapper });
  }

  // Keep untouched copies for our own use.
  const parse = JSON.parse.bind(JSON);
  const stringify = JSON.stringify.bind(JSON);
  const rawText = Response.prototype.text; // reads a body without our wrapper

  // ------------------------------------------------------------------------
  // 1. Initial page data: window.ytInitialPlayerResponse / ytInitialData
  //    Cleaned when first read (by the player), not when assigned: by then
  //    Snip's on/off state has certainly arrived from youtube.js.
  // ------------------------------------------------------------------------
  for (const name of CONFIG.initialGlobals) {
    try {
      let value = window[name];
      let checked = false;
      Object.defineProperty(window, name, {
        configurable: true,
        enumerable: true,
        get: () => {
          if (!checked && value && typeof value === 'object') {
            checked = true;
            cleanObject(value);
          }
          return value;
        },
        set: (v) => {
          value = v;
          checked = false;
        }
      });
    } catch {
      /* YouTube defined it non-configurable first: JSON.parse etc. still apply */
    }
  }

  // ------------------------------------------------------------------------
  // 2. JSON.parse
  // ------------------------------------------------------------------------
  wrapMethod(JSON, 'parse', (target, self, args) => {
    const result = Reflect.apply(target, self, args);
    if (looksLikeYouTubeData(result)) cleanObject(result);
    return result;
  });

  // ------------------------------------------------------------------------
  // 3. fetch + Response.prototype.json / .text
  // ------------------------------------------------------------------------
  const cleanedResponses = new WeakSet();

  wrapMethod(window, 'fetch', (target, self, args) => {
    const promise = Reflect.apply(target, self, args);
    if (!enabled() || !isAdEndpoint(urlOf(args[0]))) return promise;
    return promise.then(async (response) => {
      try {
        if (!response.ok) return response;
        const text = await Reflect.apply(rawText, response.clone(), []);
        const cleaned = cleanText(text);
        if (cleaned === text) {
          cleanedResponses.add(response);
          return response;
        }
        const replacement = new Response(cleaned, {
          status: response.status,
          statusText: response.statusText,
          headers: response.headers
        });
        for (const prop of ['url', 'type', 'redirected']) {
          Object.defineProperty(replacement, prop, { value: response[prop] });
        }
        cleanedResponses.add(replacement);
        return replacement;
      } catch {
        return response;
      }
    });
  });

  // Responses that didn't go through the fetch wrapper (e.g. created by
  // another wrapper first) are cleaned when they are read.
  wrapMethod(Response.prototype, 'text', (target, self, args) => {
    const p = Reflect.apply(target, self, args);
    if (cleanedResponses.has(self) || !enabled() || !isAdEndpoint(self?.url || '')) return p;
    return p.then((text) => cleanText(text));
  });
  wrapMethod(Response.prototype, 'json', (target, self, args) => {
    const p = Reflect.apply(target, self, args);
    if (cleanedResponses.has(self) || !enabled() || !isAdEndpoint(self?.url || '')) return p;
    return p.then((obj) => cleanObject(obj));
  });

  // ------------------------------------------------------------------------
  // 4. XMLHttpRequest
  // ------------------------------------------------------------------------
  const xhrUrl = new WeakMap(); // xhr -> url
  const xhrCache = new WeakMap(); // xhr -> { raw, text?, json? }

  wrapMethod(XMLHttpRequest.prototype, 'open', (target, self, args) => {
    try {
      xhrUrl.set(self, urlOf(args[1]));
    } catch {
      /* ignore */
    }
    return Reflect.apply(target, self, args);
  });

  const xhrWatched = (xhr) => xhr && xhr.readyState === 4 && enabled() && isAdEndpoint(xhrUrl.get(xhr) || '');

  wrapGetter(XMLHttpRequest.prototype, 'responseText', (target, self, args) => {
    const raw = Reflect.apply(target, self, args);
    if (!xhrWatched(self)) return raw;
    const c = xhrCache.get(self);
    if (c && c.raw === raw && 'text' in c) return c.text;
    const text = cleanText(raw);
    xhrCache.set(self, { ...c, raw, text });
    return text;
  });

  wrapGetter(XMLHttpRequest.prototype, 'response', (target, self, args) => {
    const raw = Reflect.apply(target, self, args);
    if (!xhrWatched(self)) return raw;
    const type = self.responseType;
    if (type === '' || type === 'text') {
      const c = xhrCache.get(self);
      if (c && c.raw === raw && 'text' in c) return c.text;
      const text = cleanText(raw);
      xhrCache.set(self, { ...c, raw, text });
      return text;
    }
    if (type === 'json') return cleanObject(raw); // same object each time: cleaned once
    return raw;
  });
})();
