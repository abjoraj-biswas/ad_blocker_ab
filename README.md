# Snip

**Website: <https://abjoraj-biswas.github.io/snip/>**

**Snip: cut out ads and trackers.** A personal ad blocker: a Chrome extension plus a desktop
app for **macOS** and **Windows**. **Current version: 1.5.0** (extension and apps).

## Download

**[Get the latest version](https://github.com/abjoraj-biswas/snip/releases/latest)** for Chrome,
Mac (Apple chip) and Windows 10/11. The release page has the install steps, and
[CHANGELOG.md](CHANGELOG.md) lists what changed in each version.

## What's in this repository

| Part | What it blocks | How |
|---|---|---|
| **`chrome-extension/`** | Ads, trackers, leftover ad boxes, YouTube video ads, in Chrome | Manifest V3 `declarativeNetRequest` rules, cosmetic CSS, YouTube scripts that remove video ads before they play |
| **Desktop app** (`desktop-mac/`, `desktop-windows/`) | Ad/tracker domains for **every app and browser** on the computer | A managed section of the system hosts file, or (optional) a local DNS filter |

The desktop app also keeps **lifetime statistics**: everything blocked since you first used
it, stored in one small file on this computer and never uploaded (section 3).

### Renamed from MyAdBlocker

Up to v1.0.0 this project was called **MyAdBlocker**. Snip 1.1.0 is the same app with a new
name, and upgrading keeps everything. What happens automatically:

| What | How |
|---|---|
| **Hosts file** | A section with the old `# >>> MyAdBlocker START` / `END` markers is recognised as Snip's. The next change replaces it with one `# >>> Snip` section in the same atomic write; turning protection off, Restore and uninstalling remove it too. There is never more than one section. |
| **Hosts backup** | The new name is `hosts.snip.bak`. If only `hosts.myadblocker.bak` exists, it's the true original: it's copied to the new name (the old file is kept) and used by Restore. |
| **Settings, lists, statistics** | On first start, if the old folder exists and Snip's has no data yet, `settings.json`, `stats.db` (+ `stats.backup.db`), the blocklist cache and the saved DNS settings are copied from `MyAdBlocker` to `Snip` (macOS: `~/Library/Application Support/`, Windows: `%APPDATA%\`). The old folder is left as it was, the log says what was copied, and a note `migrated-from-MyAdBlocker.txt` is left in the new folder. |
| **Start at login** | If it was on, the old LaunchAgent `com.myadblocker.app` (macOS) or the scheduled task **MyAdBlocker** (Windows) is removed and Snip's (`com.snip.desktop` / **Snip**) is created. |
| **Old copy still running** | Snip says so and asks you to quit MyAdBlocker first. |
| **Old app still installed** | macOS: if `MyAdBlocker.app` is still in Applications, Snip says once that it can go to the Bin. Windows: the Snip installer **upgrades** the old install (same AppId, one entry in Installed apps), closes the old app, and removes `C:\Program Files\MyAdBlocker` and its shortcuts. |
| **Chrome extension** | MyAdBlocker 1.0 had no fixed extension ID, so Chrome sees Snip as a new extension: export the settings in MyAdBlocker and import them in Snip (Backup). Lists and the total count come with it, and `myadblocker-settings-*.json` files import as they are. Updates between Snip versions keep everything. |
| **Command line** | `SNIP_HOSTS` replaces `MYADBLOCKER_HOSTS`; the old variable still works for now. |

The old logs (`~/Library/Logs/MyAdBlocker`, `%LOCALAPPDATA%\MyAdBlocker`) and the old data
folder aren't needed after the upgrade; delete them whenever you like.

### Folder layout

```
adblocker/
  chrome-extension/   the Chrome extension
  design/             tokens.json + build-tokens.js (one theme for everything),
                      website/ (the approved website design)
  website/            the website, published on GitHub Pages (plain HTML and CSS)
  logo/               the logo artwork, all sizes
  desktop-shared/     ALL desktop app logic, used by both apps:
                        hosts_manager.py  the marked hosts-file section (pure, tested)
                        blocklists.py     download + parse + merge the lists
                        controller.py     what the UI and the CLI call
                        settings.py, fonts.py, theme.py (generated), ui.py
                        platform_base.py  the OS interface the UI/controller talk to
                        app_main.py       startup + command line, shared by both apps
                        migration.py      upgrading from MyAdBlocker (the old name)
                        legacy.py         the old names it recognises
                        stats.py          lifetime statistics (SQLite, local only)
                        stats_ui.py       the Statistics page
                        dns_filter.py     the local DNS filter (counts every blocked lookup)
                        dns_service.py    runs the DNS filter as a background service
                        native_host.py    the Chrome bridge: counts, backups, extension updates
                        updater.py        finds, downloads and checks new versions; data backups
                        update_ui.py      the update banners and Settings → Updates
                        extension_files.py  the extension's permanent folder
                        status_icon.py, single_instance.py, iconkit.py
                        assets/           fonts, mark.png, icon.png
                        tests/            run on any OS
  desktop-mac/        main.py, platform_mac.py, menubar.py, make_icons.py,
                      build.sh, Snip.spec, requirements.txt, tests/
  desktop-windows/    main.py, platform_windows.py, tray.py, make_icons.py,
                      build.bat, Snip.spec, requirements.txt,
                      installer/Snip.iss, tests/
  scripts/            bump-version.mjs (one version number everywhere)
  release/            release notes and the release page's screenshots
  .github/workflows/  build-mac.yml, build-windows.yml, build-extension.yml, release.yml,
                      pages.yml (publishes website/)
```

Each app's `main.py` is a few lines: it makes `../desktop-shared` importable (when run from
source), installs its platform (`MacPlatform` / `WindowsPlatform`) and starts the shared app.
The UI and controller only ever talk to the `Platform` interface, never to OS-specific code.
Each `Snip.spec` bundles `desktop-shared` and its assets, so each built app is
self-contained.

Use both. The hosts file can only block whole domains, so it can't touch ads served from the
same domain as the content (YouTube, for example). The extension covers that.

There are no analytics and no accounts. The only network requests are the blocklist downloads
(when you ask for them, or every 7 days if you turn that on in the desktop app) and the check for
a new version of Snip on GitHub (once a day; can be switched off). The DNS filter, if you turn it on, passes your normal
lookups on to the DNS server your network already uses, exactly as before.

## Design: one theme for both apps

The extension and the desktop app share one look: the logo in `logo/`, the fonts Unbounded (titles, big numbers) and Manrope (everything else),
and one set of design tokens.

| Folder / file | What it is |
|---|---|
| `logo/` | The logo ("The Cut"): app icon, mark, menu bar icon. See `logo/brand-sheet.png`. |
| `design/tokens.json` | **The single source of truth**: colours (light and dark), font sizes, spacing, corner radius. |
| `design/build-shapes-font.py` | Builds `desktop-shared/assets/fonts/SnipShapes.ttf` (the Mac app's icons) from `desktop-shared/render.py`. Run it again after changing an icon; needs `fonttools` and `Pillow`. |
| `design/build-tokens.js` | Generates `chrome-extension/styles/tokens.css`, `desktop-shared/theme.py` and `website/css/tokens.css` from the tokens. |
| `chrome-extension/styles/components.css` | Shared extension components: toggle, pill, stat card, buttons, inputs, list rows. |
| `chrome-extension/fonts/`, `desktop-shared/assets/fonts/` | Unbounded and Manrope, bundled locally (SIL Open Font License, see the `*-OFL.txt` files). No web fonts. The extension has the variable fonts; `design/build-fonts.py` makes the desktop apps' files from them. |

Colours: **Signal** `#EE4B2B` (brand, toggles, big numbers), **Ink** `#16130F` (text),
**Paper** `#F5F0E8` (background). Buttons use a slightly deeper red, `#D63F21`, so white text
on them passes WCAG AA contrast. Both UIs follow the system light or dark mode. The desktop
app can also be set to always use light or dark, under Settings → Appearance.

**To change a colour or size**, edit `design/tokens.json`, then run:

```bash
cd adblocker
node design/build-tokens.js      # regenerates tokens.css and theme.py
```

Reload the extension and restart the app (or rebuild the .app). Don't edit `tokens.css` or
`theme.py` by hand, because the script overwrites them.

### The website (`website/`)

**<https://abjoraj-biswas.github.io/snip/>**: plain HTML, CSS and one small script, with no
build step. `website/index.html` follows the approved design in `design/website/index.html`,
animations included. Colours and sizes come from `design/tokens.json` (dark colours, plus the
`website` section), through `website/css/tokens.css`. The fonts are self-hosted
(`website/fonts/`, with their OFL licences), and the only request to another site is the one
to GitHub's API for the latest release, so visitors aren't tracked.

`website/js/site.js` picks the download for the visitor's computer (Mac, Windows, or the
Download section for anything else) and fills in the real files, sizes and version from the
latest published release (kept for an hour). Without JavaScript, or if GitHub can't be
reached, every download link goes to the latest release page.

`.github/workflows/pages.yml` publishes the folder to GitHub Pages on every push to `main`
that changes it, and can be run by hand (Actions → Website (GitHub Pages) → Run workflow).
It needs **Settings → Pages → Build and deployment → Source: GitHub Actions**.

| To update | Run |
|---|---|
| Colours or sizes | `node design/build-tokens.js` |
| The site's address (custom domain) | edit `design/website.json`, then `node design/build-website-meta.js` (canonical and sharing tags, robots.txt, sitemap.xml, and the links in this README, the release notes, the app and the extension) |
| Fonts | download the two variable fonts from google/fonts, then `python design/build-website-fonts.py <folder>` (needs `fonttools` and `brotli`) |
| Extension screenshots, sharing image | `node design/website-screenshots.mjs <shots folder>` (needs Playwright) |
| App screenshot | capture Snip.app with demo data, as described in `design/website-images.sh`. Only the window content is used: the site draws the window frame, and `design/website-clean-edges.py` paints over the title-bar line and the rounded corners |
| Images (WebP + PNG) | `design/website-images.sh <shots folder>` (needs `cwebp`, and Pillow for the app screenshot) |
| Version number | `node scripts/bump-version.mjs <version>` (also changes the website) |
| Test the downloads | `node design/test-website.mjs` (mocked GitHub API: Mac, Windows, Linux, phones, failures, missing files, cache, no JavaScript) |

Screenshots of the site next to the design, at 1440, 390 and 320 px, are in `screenshots/website/`, with a side-by-side video of the scroll effects (`scroll-1440.mp4`). The scroll effects (the app window growing into place, the popup gliding in, the words lighting up) need scroll-driven animations; other browsers show the static layout, and reduced motion turns them off.

**To change the logo**, replace the files in `logo/` and run
`node chrome-extension/scripts/generate-icons.js` and `make_icons.py` in `desktop-mac/` or
`desktop-windows/` (`build.sh` / `build.bat` run it for you).

---

## 1. Chrome extension

### Load it

1. Open **`chrome://extensions`** in Chrome.
2. Turn on **Developer mode** (top-right switch).
3. Click **Load unpacked** and select the **`adblocker/chrome-extension`** folder (for working on
   Snip), or the permanent folder from the desktop app's **Settings → Updates → Chrome extension**
   (for using it; only this copy can update itself, see section 8). Both have the same ID, so you
   can switch between them and keep the data. Leave Developer mode on: Chrome needs it.
4. Pin it: click the puzzle-piece icon in the toolbar, then the pin next to **Snip**.

After you edit any extension file, press the **↻ reload** button on its card in `chrome://extensions`.

### Features

- **Network blocking**: a static ruleset (`rules/rules.json`, 29,000 domains: a hand-picked
  list plus EasyList's domain rules). Ad domains are blocked when *another* site loads them, so
  you can still visit the ad companies' own websites.
- **Badge**: Chrome's built-in counter of requests blocked on the current tab.
- **Popup**: a big round power button (Signal red when protected, outlined when the site is
  paused, grey when off), the status, the current site, blocked on this page and all time,
  **Pause on this site** / **Resume blocking**, and links to Statistics and Settings (they open
  the options page on that tab).
- **Cosmetic filtering** (`content/cosmetic.js`): hides leftover ad boxes (AdSense `ins`,
  GPT `div-gpt-ad`, Taboola/Outbrain widgets, `[data-ad-slot]`, …), including ones that load
  later.
- **YouTube**: video ads never play. Three layers:
  1. **Ads removed from the data** (`content/youtube-main.js`, runs in the page's own
     JavaScript world before YouTube's code). The ad fields (`adPlacements`, `adSlots`,
     `playerAds`, … and feed/search/Shorts ad renderers) are deleted from YouTube's player
     data wherever it arrives: the page's `ytInitialPlayerResponse` / `ytInitialData`,
     `JSON.parse`, `fetch` / `Response.json()` / `.text()` and `XMLHttpRequest` for the
     `/youtubei/v1/player|next|browse|reel|search` endpoints. The player never learns there was
     an ad. The video data (`streamingData`, `videoDetails`, `captions`) is never touched, and
     on any error the original data is used.
  2. **Backup** (`content/youtube.js`): if an ad still gets through, a MutationObserver sees
     the player's `ad-showing` class at once, mutes the ad, clicks *Skip* as soon as the button
     exists and jumps the ad to its end. Your volume and speed are restored afterwards. It also
     hides overlay, banner, companion, feed, search and Shorts ads with CSS.
  3. **Network rules** (`rules/youtube.json`): YouTube's ad and ad-tracking endpoints
     (`/pagead/`, `/api/stats/ads`, `/ptracking`, `/get_midroll_*`, doubleclick,
     googleadservices, googlesyndication). Video playback (`googlevideo.com/videoplayback`) and
     the `youtubei` API are never blocked; `validate.js` checks that.

  Removed and skipped ads count in the popup, the badge and the desktop app's statistics
  (as `youtube-video-ads`). Turning protection off or pausing youtube.com leaves YouTube
  completely alone (the change applies on the next page load).

  **When ads come back after a YouTube update:** the field names, endpoints and selectors are in
  the `CONFIG` block at the top of `content/youtube-main.js` (data) and `content/youtube.js`
  (page elements). Open a video with DevTools, look at `ytInitialPlayerResponse` for the new ad
  fields, update `CONFIG`, reload the extension and run the tests below.
- **Options page**: allowlist (paused sites) and your own block domains, with the date each was
  added; stats (all time, today, the last page, YouTube ads, and a chart of the last 7 days, 30 days or 12 months) with a reset; import/export of
  settings as JSON (an import replaces the current lists); and the power button.
- **Desktop statistics** (`desktop-bridge.js`): if the desktop app is installed, the extension
  sends it the number of blocked requests per domain, once a minute, through Chrome's
  *native messaging* (a direct pipe to a program on this computer, no network). They appear on
  the app's Statistics page as "Chrome extension". If the app isn't installed, the counts wait
  in the extension (up to 30 days) and nothing else happens.

**Updating from an older copy of the extension:** the manifest now contains a fixed `key`, so
the extension always has the same ID (`jejkcfepcpnlbioppnkpbcbdplpndlef`). The desktop app
only accepts counts from that ID. Chrome treats it as a **new** extension, so its settings and
counters start fresh. Before you reload it, open the old one's **Options → Export** and import
the file afterwards. (This is only about copies from before 1.1.0, which had no `key`.)

**Never change the `key`:** another key is another ID, and for Chrome that's another extension
without the user's data. `validate.js` checks it. Its private half was not kept. It's only
needed to pack a `.crx` file with this ID, not to load or update the folder.

### Rebuild the rules or icons (optional, needs Node 18+)

```bash
cd adblocker/chrome-extension
node scripts/build-rules.js             # curated list + EasyList (downloads easylist.txt)
node scripts/build-rules.js --privacy   # …plus EasyPrivacy
node scripts/build-rules.js --offline   # curated list only (~230 rules), no network
node scripts/generate-icons.js          # copies icons from ../logo into icons/
node scripts/validate.js                # check manifest + rules before loading
```

`build-rules.js` keeps only plain `||domain^` rules (no paths or wildcards) and caps the total at
29,000, under Chrome's 30,000 static-rule limit. The curated list lives in
`scripts/curated-domains.js`. After rebuilding, reload the extension.

### Test the options page (needs Playwright's Chromium, see below)

```bash
cd adblocker/chrome-extension
node scripts/test-stats.mjs                          # dates, history, number formatting
node scripts/test-transfer.mjs                       # versions, backups, merging without double counting
npx -y -p playwright node scripts/test-update.mjs    # updating and moving, end to end, with a fake GitHub
npx -y -p playwright node scripts/test-options.mjs   # screenshots + behaviour, no network
```

### Test the YouTube blocking (needs Playwright's Chromium)

```bash
cd adblocker/chrome-extension
npx -y playwright install chromium                          # once (~150 MB)
npx -y -p playwright node scripts/test-youtube-offline.mjs  # exact, no network: fake YouTube data
npx -y -p playwright node scripts/test-youtube-live.mjs     # the real youtube.com (opens a window)
```

The offline test checks every way the data can arrive, that the video data is untouched, that
the wrappers look native, counting, and that nothing is touched when protection is off or the
site is paused. The live test opens popular music videos, a long video, the home page and a
search page with Snip on (no `ad-showing` ever, the video plays, no ad visible, screenshots in
`screenshots/youtube/`), then uses the real popup to turn protection off and to pause
youtube.com and checks that Snip leaves YouTube alone.

---

## 2. Desktop app: how it works (both platforms)

The app adds this block to the end of the hosts file and never changes any line outside it
(a section with the old MyAdBlocker markers is replaced in place, see above):

```
# >>> Snip START
# Managed by Snip. Do not edit by hand; changes are overwritten.
0.0.0.0 ads.example.com
…
# >>> Snip END
```

- The first time it writes, it backs up the original to `hosts.snip.bak` next to the
  hosts file.
- Every write is atomic (temp file in the same folder, then a rename), then read back to check
  that security software didn't silently undo it, then the DNS cache is flushed.
- If the markers are ever damaged (a START with no END, say), the app refuses to write and
  tells you.
- Same features, UI and theme on both platforms:
  - Dashboard, Blocklists (StevenBlack, AdGuard DNS, OISD small), Custom block list and
    allowlist (the allowlist wins), Settings (start at login, auto-update every 7 days,
    restore original, appearance).
  - A menu bar (Mac) / system tray (Windows) icon with Enable, Disable, Open quick panel, Open
    and Quit; it's in colour when on and grey when off. Closing the window keeps the app
    running there. On Windows, a left-click on the icon opens the quick panel.
  - Only one copy runs. Opening it again brings the existing window to the front.
- Command line (both platforms): `--status`, `--enable`, `--disable`, `--update`, `--restore`,
  `--restore-dns` (emergency: switch the DNS filter off) and `--background` (start hidden;
  used at login).

### Blocking method: hosts file or DNS filter (Settings → Blocking method)

| | **Hosts file** (default) | **DNS filter** |
|---|---|---|
| How | Adds the domains to the system hosts file | A small DNS server on `127.0.0.1` / `::1` (port 53) answers `0.0.0.0` for blocked names and passes everything else on to your network's normal DNS server |
| Statistics | Only the Chrome extension's blocks can be counted (the hosts file can't count anything) | **Every** blocked lookup, from every app and browser |
| Turning protection on/off | A password (Mac) / file write each time | Instant, no password |
| Runs as | Nothing extra | macOS: a LaunchDaemon `com.snip.dnsfilter` (binds port 53 as root, then immediately drops to your user). Windows: a Task Scheduler task **Snip DNS** running as SYSTEM, started at boot and restarted if it stops |

Switching to the DNS filter (one password prompt on the Mac, nothing extra on Windows):

1. saves your current DNS settings to `dns_original.json` in the app's data folder,
2. starts the filter and **waits until it answers**. If it doesn't, nothing is changed.
3. points every active network connection's DNS at `127.0.0.1` and `::1`,
4. removes Snip's section from the hosts file (otherwise the hosts file would answer
   first and nothing could be counted).

Switching back restores exactly the saved DNS settings (automatic/DHCP or your own servers),
stops the filter and writes the hosts-file section again. Uninstalling does the same.

**If the internet stops working with the DNS filter on**, the filter isn't answering (the
Dashboard says so too). Fix it with any of these:

- In the app: **Settings → Blocking method → Hosts file**.
- Command line: `Snip --restore-dns` (from source: `python main.py --restore-dns`).
- By hand, macOS: `networksetup -setdnsservers Wi-Fi Empty` (repeat for each service in
  `networksetup -listallnetworkservices`), then
  `sudo launchctl bootout system/com.snip.dnsfilter`.
- By hand, Windows (admin PowerShell):
  `Get-NetAdapter | Set-DnsClientServerAddress -ResetServerAddresses`, then
  `schtasks /Delete /TN "Snip DNS" /F`.

---

## 3. Lifetime statistics

The Statistics page (and the Dashboard's milestone notes) show everything Snip has
blocked **since you first used it**. It is all kept in one SQLite file on this computer.
**Nothing is ever uploaded or sent anywhere.** There's no retention setting: statistics are never
deleted automatically.

### Where the file is

| | Folder | Files |
|---|---|---|
| **macOS** | `~/Library/Application Support/Snip/` | `stats.db`, `stats.backup.db` |
| **Windows** | `%APPDATA%\Snip\` (e.g. `C:\Users\you\AppData\Roaming\Snip\`) | `stats.db`, `stats.backup.db` |

**Settings → Statistics → Open statistics folder** opens it. While the app is running you may
also see `stats.db-wal` and `stats.db-shm` next to it; they're part of the database.

### What the Statistics page shows

- **Lifetime** card: total ads and trackers blocked "since 9 Dec 2026", total protected time,
  days used and blocklist updates, split into DNS filter and Chrome extension.
- **Chart** for 24 hours / 7 days / 30 days / 1 year / All time. It groups by hour, day, week
  or month automatically, so long periods stay readable.
- **Top blocked domains** for 24 hours / 7 days / 30 days / All time.
- **Milestones** ("Milestone: 10,000 ads and trackers blocked…") appear once, as a line of text
  on the Dashboard.

Where the counts come from: the **DNS filter** (every app, when Blocking method = DNS filter)
and the **Chrome extension** (through native messaging). They are stored separately and added
together. "Protected time" counts the time the app is running with protection on and working.

### How it stays small and correct forever

| Layer | Kept | Size |
|---|---|---|
| Lifetime totals (total blocked, protected time, first use, blocklist updates) | forever | one row |
| Per-day totals | forever | one row per day (~365 rows a year) |
| Per-domain lifetime counts | forever | one row per domain, updated in place |
| Per-hour detail (and per-domain per-hour, for the short periods) | last 90 days | then rolled up into the per-day table and removed |

- Each save writes the detail rows **and** the lifetime totals in one transaction, so they
  always add up (this is checked when the app starts, and repaired from the daily rows if
  needed).
- The roll-up folds the hourly detail into the daily rows **before** deleting it, so totals
  never change.
- SQLite **WAL** mode with full sync, saved every 2–5 seconds: counts survive closing the app,
  a crash or a restart (at most the last few seconds can be lost).
- At startup the file is checked (`PRAGMA integrity_check`). If it's damaged, it's renamed to
  `stats.corrupt-<date>.db` (never deleted), the app continues from `stats.backup.db` if that
  is healthy (or starts fresh), and **tells you** which happened.
- **Automatic backup** once a day to `stats.backup.db` (SQLite's online backup, safe while the
  app is running).
- A `schema_version` table and step-by-step migrations, so app updates never wipe statistics.
  If an older app finds a newer database, it refuses to touch it rather than damage it.
- Kept when you **uninstall** (on both platforms), so a reinstall continues the same totals.

### Back up, move to a new computer, or delete

- **Back up:** copy `stats.db` from the folder above (best with the app closed; or use
  `stats.backup.db`, which is always a complete copy from today). Or use **Settings →
  Statistics → Export all statistics**, which writes a folder with:
  - `daily.csv`: one row per day (blocked total, DNS filter, Chrome, protected hours),
  - `domains.csv`: lifetime count per domain,
  - `statistics.json`: everything, for importing.
- **Move to a new computer:** either quit the app on both computers and copy `stats.db` into
  the same folder on the new one (Mac ↔ Windows works too), or **Export** on the old one and
  **Settings → Statistics → Import statistics** (pick `statistics.json`) on the new one. Import
  **merges**: importing the same file twice, or a file that already contains this computer's
  counts, never counts anything twice. Statistics from two computers add up.
- **Start over:** **Settings → Statistics → Reset all statistics…**. The dialog shows the lifetime
  total that will be erased, and you have to type `RESET`. Export first if you might want them
  back: export → reset → import gives back exactly the same totals.
- **Delete completely:** quit the app and delete `stats.db`, `stats.backup.db` (and any
  `stats.db-wal`, `stats.db-shm`, `stats.corrupt-*.db`) from the folder above. Uninstalling does
  **not** delete them.

---

## 4. macOS app (`desktop-mac/`)

**Safety:** the app runs as your normal user, never as root. Each change asks for your password
in the standard macOS dialog, then one small root script backs up, swaps the file in with one
atomic `mv`, and runs `dscacheutil -flushcache; killall -HUP mDNSResponder`. If anything fails
or you cancel, `/etc/hosts` is left exactly as it was.

### Run from source

Requires Python 3.10+ **with Tk**. The [python.org installer](https://www.python.org/downloads/)
includes it. With Homebrew's Python, run `brew install python-tk` first.

```bash
cd adblocker/desktop-mac
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python main.py
```

### Build the .app

```bash
cd adblocker/desktop-mac
./build.sh
```

This installs the requirements into `desktop-mac/.venv`, runs the shared and macOS tests,
generates the icons, builds **`desktop-mac/dist/Snip.app`** from `Snip.spec` and
ad-hoc signs it. Drag it to **/Applications**. (GitHub Actions also builds it: see section 6.)

**First launch: "unidentified developer".** The app isn't notarized (that needs a paid Apple
Developer account). Open it once, close the warning, then go to **System Settings → Privacy &
Security** and click **Open Anyway**. On macOS 14 or older, right-click the app → **Open** also
works. Only once.

### Where things are stored (macOS)

| What | Where |
|---|---|
| Hosts file / backup | `/etc/hosts` / `/etc/hosts.snip.bak` |
| Settings + list cache | `~/Library/Application Support/Snip/` |
| Lifetime statistics | `~/Library/Application Support/Snip/stats.db` (+ `stats.backup.db`) |
| Log | `~/Library/Logs/Snip/` (`snip.log`, `dns-filter.log`, `chrome-bridge.log`) |
| Start at login | `~/Library/LaunchAgents/com.snip.desktop.plist` |
| DNS filter (if on) | `/Library/LaunchDaemons/com.snip.dnsfilter.plist`, saved DNS settings in `dns_original.json` |
| Chrome bridge | `~/Library/Application Support/Google/Chrome/NativeMessagingHosts/com.snip.stats.json` (and the same for Edge, Brave, Chromium if installed) |

**Uninstall (macOS):** in the app, turn on **Settings → Blocking method → Hosts file** if the DNS
filter is on, turn protection off, then quit and delete the app. Statistics stay in the folder
above until you delete them.

### Getting your old hosts file back (macOS)

In the app: **Settings → Restore original…**, or just turn protection off (removes only our
section). Last resort, in Terminal:

```bash
sudo cp /etc/hosts.snip.bak /etc/hosts
sudo dscacheutil -flushcache; sudo killall -HUP mDNSResponder
```

---

## 5. Windows app (`desktop-windows/`)

**How it differs from the Mac app:**

- **Admin rights:** the built `Snip.exe` asks for administrator rights (UAC) when it
  starts, because it writes `C:\Windows\System32\drivers\etc\hosts`. When run from source
  without admin rights, it relaunches itself through the UAC prompt.
- **Writing:** temp file + `os.replace`. If the hosts file has the **read-only** attribute, the
  app clears it, writes, and puts it back (even if the write fails).
- **DNS:** `ipconfig /flushdns`, run hidden.
- **Start with Windows:** a Task Scheduler task called **Snip** that runs at sign-in
  "with highest privileges", so there's no UAC prompt at every boot. Turning the setting off
  deletes the task.
- **Look:** Unbounded and Manrope are loaded privately for the app (falls back to Segoe UI); the window follows
  the Windows light/dark setting, including a dark title bar; it's sharp on high-DPI screens.

### Where things are stored (Windows)

| What | Where |
|---|---|
| Hosts file / backup | `C:\Windows\System32\drivers\etc\hosts` / `hosts.snip.bak` next to it |
| Settings + list cache | `%APPDATA%\Snip\` |
| Lifetime statistics | `%APPDATA%\Snip\stats.db` (+ `stats.backup.db`) |
| Log | `%LOCALAPPDATA%\Snip\logs\` (`snip.log`, `dns-filter.log`, `chrome-bridge.log`) |
| Start with Windows | Task Scheduler → Task Scheduler Library → **Snip** |
| DNS filter (if on) | Task Scheduler → **Snip DNS** (SYSTEM, at boot) |
| Chrome bridge | `SnipHost.exe` next to the app (no admin rights, so Chrome can start it), registered under `HKCU\Software\Google\Chrome\NativeMessagingHosts\com.snip.stats` (and Edge, Brave, Chromium) |

### Option A: build it on a Windows PC

1. Install **Python 3.10+** from [python.org](https://www.python.org/downloads/) (tick
   *Add python.exe to PATH*; Tk is included by default).
2. Copy or clone the whole `adblocker` folder (the app needs `desktop-shared`, `logo` and
   `desktop-windows` side by side).
3. In a Command Prompt:

   ```bat
   cd adblocker\desktop-windows
   build.bat
   ```

   This creates `.venv`, installs the requirements, runs the tests, makes `icon.ico`, and
   builds **`desktop-windows\dist\Snip\Snip.exe`** (windowed, `--uac-admin`).
4. *(Optional) installer:* install [Inno Setup 6](https://jrsoftware.org/isdl.php), then:

   ```bat
   "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\Snip.iss
   ```

   → `desktop-windows\installer\Output\Snip-Setup-v<version>.exe`

Run from source instead: `cd adblocker\desktop-windows`, `py -3 -m venv .venv`,
`.venv\Scripts\python -m pip install -r requirements.txt`, `.venv\Scripts\python main.py`.

### Option B: let GitHub build it (no Windows PC needed to build)

Push the repo to GitHub. The **Build Windows app** workflow (`.github/workflows/build-windows.yml`)
runs on every push, or by hand from **Actions → Build Windows app → Run workflow**. It runs the
tests, builds with PyInstaller, smoke-tests the `.exe` on a copy of the hosts file, builds the
installer with Inno Setup, and uploads the installer and the portable zip. Download them from the
run's page under **Artifacts → Snip-Windows**.

### Install on Windows

1. Run **Snip-Setup-v….exe** from the [latest release](https://github.com/abjoraj-biswas/snip/releases/latest). Windows SmartScreen may say *"Windows protected your PC"*
   because the installer isn't code-signed: click **More info → Run anyway**.
2. Choose whether you want a desktop shortcut. You get a Start Menu entry either way.
3. Start Snip and click **Yes** in the UAC prompt (every launch, except when it starts
   automatically at sign-in).
4. Flip the switch on. The icon lives in the system tray (it may be under the **^** overflow
   arrow; drag it onto the taskbar to keep it visible). Left-click it to open the window.

### Uninstall on Windows

**Settings → Apps → Installed apps → Snip → Uninstall** (or the Start Menu's
*Uninstall Snip*). The uninstaller:

- closes the app,
- runs `Snip.exe --uninstall`, which **removes Snip's section** from the hosts file.
  That gives you back your original file, while keeping any lines you added yourself since.
  If the markers were damaged, it restores the original from `hosts.snip.bak` instead.
- if the DNS filter was on, puts each network adapter's DNS settings back and deletes the
  **Snip DNS** task,
- removes the Chrome bridge registration,
- deletes the **Snip** start-up task and flushes the DNS cache.

It **keeps** `%APPDATA%\Snip` (your settings and your lifetime statistics, `stats.db`)
and the hosts backup, so a reinstall continues the same totals. Delete that folder by hand if
you want them gone.

### Windows Defender (important)

Windows Defender often treats *any* program that edits the hosts file as suspicious and may
report **`SettingsModifier:Win32/HostsFileHijack`**, then undo the change. Snip reads the
file back after every write, so if that happens you get a clear message instead of a false
"Protected". To allow it:

1. Open **Windows Security → Virus & threat protection → Protection history**.
2. Open the blocked item about the hosts file and choose **Actions → Allow on device**,
   **or** go to **Virus & threat protection settings → Exclusions → Add or remove exclusions →
   Add an exclusion → File** and choose `C:\Windows\System32\drivers\etc\hosts`.
3. Turn protection on again in Snip.

Other antivirus programs have similar "allow" or "exclusion" settings.

### Getting your old hosts file back (Windows)

In the app: **Settings → Restore original…**, or turn protection off. Last resort, in a
Command Prompt opened **as administrator**:

```bat
copy /Y C:\Windows\System32\drivers\etc\hosts.snip.bak C:\Windows\System32\drivers\etc\hosts
ipconfig /flushdns
```

---

## 6. Tests and CI

All suites run on a Mac (the Windows tests fake the Windows APIs and commands):

```bash
cd adblocker/desktop-mac
.venv/bin/python -m pytest -q ../desktop-shared/tests   # shared logic, any OS
.venv/bin/python -m pytest -q tests                     # macOS platform
.venv/bin/python -m pytest -q ../desktop-windows/tests  # Windows platform (mocked)
```

Run each folder separately (both apps have a `main.py`, so one combined run would mix them up).

- **Shared:** the section writer (keeps your lines, CRLF, allowlist, damaged markers), backup
  once, atomic write, restore, a reverted write being detected, the controller end to end,
  uninstall cleanup, the blocklist parser, settings, single instance.
- **Statistics:** the hourly → daily roll-up never changes totals; lifetime totals equal the sum
  of the daily rows; data survives closing and reopening and a simulated crash mid-write (a
  child process killed with `os._exit` inside a transaction, and after commits without
  closing); a damaged database is renamed to `stats.corrupt-<date>.db` and the user is told,
  with and without a healthy backup; the daily backup; migration from the older schema;
  export → reset → import gives back the same totals and importing twice adds nothing;
  period grouping, top domains, milestones, the recorder.
- **DNS filter:** a real server on a random high port with a fake upstream (never the system
  DNS): blocked A/AAAA/other answers, forwarding, TCP, truncation, health check, no loops,
  loopback-only. **Chrome bridge:** message framing, validation, each batch counted once, the
  extension ID matching the manifest key.
- **macOS:** the root script and AppleScript quoting (actually executed, unprivileged, in a temp
  folder), the cancelled password prompt, the LaunchAgent, font registration.
- **Windows (mocked):** paths, the read-only attribute (cleared, then restored, even on
  failure), `ipconfig /flushdns` with `CREATE_NO_WINDOW`, the `schtasks` arguments and task XML,
  the UAC relaunch logic, the mutex, fonts, DPI, the dark title bar and the Defender message,
  the DNS filter task and adapter settings (switched only after the filter answers, restored
  exactly), the Chrome bridge registry keys, and that the uninstaller never deletes
  `%APPDATA%\Snip`.
- **macOS DNS filter:** the root script's order (filter answering before any DNS change),
  saved settings never overwritten with `127.0.0.1`, the LaunchDaemon, and the Chrome bridge
  run end to end the way Chrome starts it.

- **Updates** (a fake GitHub on this computer): version order, asset names, missing files,
  checksums (good, wrong, missing), ETag and rate limits, interrupted downloads, foreign
  redirects, data backups and pruning. **macOS:** the real helper script with real signed apps in
  a temp "Applications" folder, also a version that doesn't start. **Windows:** a mocked
  installer, and that `Snip.iss` never touches the data folders. **Extension folder:** replacing,
  putting back, git folders refused. Settings, statistics and the hosts file must be identical
  before and after.

Try either app on a **copy** of the hosts file (no password or admin needed):

```bash
cp /etc/hosts /tmp/hosts-test
SNIP_HOSTS=/tmp/hosts-test .venv/bin/python main.py
```

**GitHub Actions** (`.github/workflows/`), on every push and by hand (*Run workflow*):

- `build-mac.yml` (macos-latest): `build.sh` (tests included) → artifact **Snip-macOS**.
- `build-windows.yml` (windows-latest): tests → PyInstaller → Inno Setup → artifact
  **Snip-Windows** (installer and portable zip).
- `build-extension.yml` (ubuntu-latest): validation, unit and browser tests → artifact
  **Snip-Chrome-extension**.
- `release.yml`: on a `v*` tag, runs the three above and creates a draft release (section 7).

---

## 7. How to make a release

The example is 1.5.0.

1. **Set the version** in all files at once:

   ```bash
   node scripts/bump-version.mjs 1.5.0
   ```
2. **Write about it:** add `## [1.5.0] - <date>` to `CHANGELOG.md`, write
   `release/RELEASE_NOTES_v1.5.0.md` (copy the last one, and change the version in its links), and
   put the screenshots in `release/screenshots/v1.5.0/`. Write each paragraph of the notes on one
   line, because GitHub shows every line break in release notes. Keep the `<!-- checksums -->` line: the
   workflow replaces it with the real checksums. Check everything:

   ```bash
   node scripts/bump-version.mjs --check v1.5.0
   ```
3. **Open a pull request** into `main`, wait until the checks are green, and merge it.
4. *(Optional)* **Rehearse:** **Actions → Release → Run workflow** on `main` builds everything
   without creating a release.
5. **Tag it.** This starts the release workflow:

   ```bash
   git checkout main && git pull
   git tag -a v1.5.0 -m "Snip v1.5.0"
   git push origin v1.5.0
   gh run watch
   ```
6. **Publish the draft:** open <https://github.com/abjoraj-biswas/snip/releases>, check the notes
   and files, and click **Edit → Publish release**. Nobody else sees the draft before that.

If the workflow fails because of a hiccup, re-run it (*Re-run failed jobs*): it updates the draft,
and never touches a published release. If the code needs a fix, release it as the next patch
version instead of moving the tag.

---

## 8. Updates

Everything comes from the [releases](https://github.com/abjoraj-biswas/snip/releases) of this
repository. A release counts once it's **published** (not as a draft), its tag looks like `v1.5.0`,
and it has the files `release.yml` makes, including `SHA256SUMS.txt`. Prereleases are only offered
in the desktop app, with **Beta updates** on. If the repository is renamed, copies that are already
installed no longer find updates.

**Checking:** `GET api.github.com/repos/abjoraj-biswas/snip/releases/latest`, at most once a day by
itself, with an ETag; "too many requests" answers are respected. **Downloading:** only from this
repository's release addresses and GitHub's file servers (`objects.` and
`release-assets.githubusercontent.com`). A file whose SHA-256 isn't the one in `SHA256SUMS.txt`
is deleted and never used. The checksums come from the same release, so they protect against damaged
and swapped downloads, not against someone who can publish releases here.

**Desktop app:** first a copy of `settings.json`, `stats.db`, the blocklist cache and the saved
DNS settings goes to `pre-update-<old>-to-<new>-<time>` in the data folder (the last 3 are kept).
The data itself, the hosts file and the DNS settings aren't touched.

- *macOS:* the new app is unpacked with `ditto`, and its version and signature are checked. A helper
  waits until Snip has quit, swaps the apps and opens the new one. If it doesn't report back
  within 30 seconds, the old app is put back. It only asks for the password if the app's folder
  isn't writable. Log: `~/Library/Logs/Snip/update.log`.
- *Windows:* the installer runs silently over the current version (one UAC prompt) and opens Snip
  again. The portable version points to the release page instead.

**Chrome extension:** an extension can't change its own files, so the desktop app does it over the
Chrome bridge. The window doesn't have to be open.

| What | Where |
|---|---|
| Permanent folder | macOS `~/Library/Application Support/Snip/extension`, Windows `%LOCALAPPDATA%\Snip\extension` |
| Backups of the extension's data and old files | `extension-backups` in the data folder |

"Update now" saves the extension's data, downloads and checks the zip, copies the old files,
replaces them and reloads the extension. Afterwards it compares the data with the backup and puts
back anything that is missing. A folder in a git project is never changed. Without the app, the
About tab shows how to update by hand.

---

## Known limitations

- **Same-domain ads.** Hosts-file blocking works on whole domains. YouTube, Facebook and
  Instagram serve ads from the same domains as their content, so the desktop app can't block
  them without breaking the site. The Chrome extension handles YouTube ads separately.
- **YouTube changes often.** Ads may come back after a YouTube update; update the `CONFIG`
  blocks in `content/youtube-main.js` / `content/youtube.js` (see section 1).
- **YouTube may make you wait instead.** When an ad isn't watched, YouTube's *server* sometimes
  holds the video back for about as long as the ad would have run: a black player with a
  spinner, then the video starts on its own, with no ad. In testing this was 7–35 s on some
  videos and 0–2 s on others. It happens on the server, so no browser extension can remove it;
  the ads themselves still never play.
- **Your own DNS settings can bypass the hosts file.** Some browsers and features resolve names
  themselves:
  - "Secure DNS" / DNS over HTTPS in Chrome, Edge or Firefox (with a custom provider)
  - iCloud Private Relay (Safari on Mac)
  - VPN apps and DNS profiles that send DNS elsewhere

  If blocking seems not to work, check those settings.
- **Mac: password prompts.** Every change to `/etc/hosts` needs your admin password. That's
  deliberate: the app never runs as root in the background.
- **Mac: menu bar icon not visible?** With a notch or a menu bar manager (Bartender, Ice, Hidden
  Bar), it may be in the overflow. Also check **System Settings → Menu Bar**.
- **Windows: UAC prompt at every manual launch.** The app runs as administrator. The start-up
  task avoids the prompt at sign-in.
- **Windows: not code-signed.** SmartScreen warns about the installer and Defender may block
  hosts edits (see *Windows Defender* above). Code signing needs a paid certificate.
- **Windows: command line output.** `Snip.exe` is a windowed app, so `--status` etc. run
  but print nothing in a console. Use `python main.py --status` from source to see output.
- **Windows: big lists.** With all three lists (~290k domains), Windows' DNS Client service can
  get slow with a very large hosts file. One or two lists is plenty.
- **Not tested on real Windows yet** in this repo's history: the Windows code was written on a
  Mac and checked with mocked tests; the first real check is the GitHub Actions run and your PC.
- **Chrome rule limits.** Chrome caps static rules at 30,000 per extension, so the extension uses
  a subset of EasyList (domain-only rules).
- **Stats.** Blocked-request counts use `onRuleMatchedDebug`, which Chrome only provides to
  unpacked (developer-mode) extensions, which is how this one is installed.
- **Statistics with the hosts-file method** can only include the Chrome extension's blocks.
  For every app, switch to the DNS filter. The DNS filter counts a blocked *name* at most once
  every 2 seconds (an app asks for IPv4 and IPv6 at the same moment), so its numbers are
  "blocked lookups", not "ads on screen".
- **DNS filter and other DNS tools.** VPNs, DNS profiles and browsers' "Secure DNS" send lookups
  elsewhere, so they bypass the filter just like the hosts file. Another program already
  using port 53 on `127.0.0.1` (some developer tools do) stops it from starting; the app then
  leaves your DNS settings unchanged and tells you.
- **Not tested here:** the real DNS switch and LaunchDaemon on macOS (they need your password
  and change system DNS), anything on real Windows, and the Chrome bridge inside real Chrome.
  The code paths are covered by the tests above, with the system calls faked.

---

## Manual steps checklist

1. **Chrome:** `chrome://extensions` → Developer mode → Load unpacked → `adblocker/chrome-extension`
   (or the unzipped download).
2. **Mac app:** `cd adblocker/desktop-mac && ./build.sh`, drag `dist/Snip.app` to
   /Applications, right-click → **Open** the first time, flip the switch, enter your password.
3. **Windows app:** get the installer (latest release, or `build.bat` + Inno
   Setup on a PC), run it (SmartScreen: **More info → Run anyway**), click **Yes** in the UAC
   prompt, flip the switch. If Defender blocks it, allow it as described above.
4. *(Optional)* **Settings → Start at login / Start with Windows.**
5. *(Optional)* **Settings → Blocking method → DNS filter** to count every blocked lookup.
   Then check that websites still load.
6. *(Optional)* **Chrome statistics:** export the extension's settings (Options → Export),
   reload the extension in `chrome://extensions` (it gets its fixed ID), import the settings,
   and open the desktop app once so it registers the bridge.
