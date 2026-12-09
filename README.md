# MyAdBlocker

A personal ad blocker in two parts:

| Part | What it blocks | How |
|---|---|---|
| **`chrome-extension/`** | Ads, trackers, leftover ad boxes, YouTube video ads, in Chrome | Manifest V3 `declarativeNetRequest` rules, cosmetic CSS, a YouTube script |
| **`desktop-app/`** | Ad/tracker domains for **every app and browser** on your Mac | A managed section of `/etc/hosts` |

Use both. The hosts file can only block whole domains, so it can't touch ads served from the
same domain as the content (YouTube, for example). The extension covers that.

There are no analytics, no accounts and no outside servers. The only network requests are
the blocklist downloads, and those happen only when you ask for them (or every 7 days, if you
turn that on in the desktop app).

## Design: one theme for both apps

The extension and the desktop app share one look: the logo in `logo/`, the font DM Sans,
and one set of design tokens.

| Folder / file | What it is |
|---|---|
| `logo/` | The logo ("The Cut"): app icon, mark, menu bar icon. See `logo/brand-sheet.png`. |
| `design/tokens.json` | **The single source of truth**: colours (light and dark), font sizes, spacing, corner radius. |
| `design/build-tokens.js` | Generates `chrome-extension/styles/tokens.css` and `desktop-app/theme.py` from the tokens. |
| `chrome-extension/styles/components.css` | Shared extension components: toggle, pill, stat card, buttons, inputs, list rows. |
| `chrome-extension/fonts/`, `desktop-app/assets/fonts/` | DM Sans, bundled locally (SIL Open Font License, see `OFL.txt`). No web fonts. |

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

**To change the logo**, replace the files in `logo/` and run
`node chrome-extension/scripts/generate-icons.js` and `python desktop-app/make_icons.py`
(`build.sh` runs `make_icons.py` for you).

---

## 1. Chrome extension

### Load it

1. Open **`chrome://extensions`** in Chrome.
2. Turn on **Developer mode** (top-right switch).
3. Click **Load unpacked** and select the **`adblocker/chrome-extension`** folder.
4. Pin it: click the puzzle-piece icon in the toolbar, then the pin next to **MyAdBlocker**.

After you edit any extension file, press the **↻ reload** button on its card in `chrome://extensions`.

### Features

- **Network blocking**: a static ruleset (`rules/rules.json`, 29,000 domains: a hand-picked
  list plus EasyList's domain rules). Ad domains are blocked when *another* site loads them, so
  you can still visit the ad companies' own websites.
- **Badge**: Chrome's built-in counter of requests blocked on the current tab.
- **Popup**: a big ON/OFF switch, requests blocked on this page and all time, the current
  site, **Pause on this site** / **Resume**, and a link to Options.
- **Cosmetic filtering** (`content/cosmetic.js`): hides leftover ad boxes (AdSense `ins`,
  GPT `div-gpt-ad`, Taboola/Outbrain widgets, `[data-ad-slot]`, …), including ones that load
  later.
- **YouTube** (`content/youtube.js`): clicks *Skip ad*, mutes video ads and plays them at 16×,
  then restores your volume and speed. It also hides banner, overlay and feed ads. The
  selectors are in the `CONFIG` block at the top of the file, so they're easy to update when
  YouTube changes its page.
- **Options page**: allowlist (paused sites), your own block domains, import/export of
  settings as JSON, and a reset for the stats.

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

---

## 2. Desktop app (macOS)

The app adds this block to the end of `/etc/hosts` and never changes any line outside it:

```
# >>> MyAdBlocker START
# Managed by MyAdBlocker. Do not edit by hand; changes are overwritten.
0.0.0.0 ads.example.com
…
# >>> MyAdBlocker END
```

**Safety**

- The app runs as your normal user, never as root.
- Each change asks for your password in the standard macOS dialog. One small script then:
  1. backs up the original to `/etc/hosts.myadblocker.bak` (first time only),
  2. copies the new file next to the old one,
  3. swaps it in with one atomic `mv`,
  4. runs `dscacheutil -flushcache; killall -HUP mDNSResponder`.
- If anything fails, or you cancel the password prompt, `/etc/hosts` is left exactly as it was.
- If the markers are ever damaged (a START with no END, say), the app refuses to write
  anything and tells you.

### Run from source

Requires Python 3.10+ **with Tk**. The [python.org installer](https://www.python.org/downloads/)
includes it. With Homebrew's Python, run `brew install python-tk` first.

```bash
cd adblocker/desktop-app
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python main.py
```

### Build the .app

```bash
cd adblocker/desktop-app
./build.sh
```

This installs the requirements into `.venv`, runs the tests, generates `icon.icns`, builds
**`dist/MyAdBlocker.app`** with PyInstaller and ad-hoc signs it. Drag it to **/Applications**.

**First launch: "unidentified developer".** The app isn't notarized (that needs a paid Apple
Developer account), so macOS will refuse to open it with a double-click the first time.
**Right-click (or Control-click) the app → Open → Open.** If you still get a warning, go to
**System Settings → Privacy & Security**, scroll down, and click **Open Anyway** next to
MyAdBlocker. You only need to do this once.

### Using it

- **Dashboard**: the Protection switch, status (Protected / Not protected), the number of
  domains blocked, and when the lists were last updated.
- **Blocklists**: tick the sources you want and click **Update now**. The download runs in the
  background with a progress bar. The lists are merged, de-duplicated and written as
  `0.0.0.0 domain` lines.
  - StevenBlack Unified (~80k domains, on by default)
  - AdGuard DNS filter (~200k)
  - OISD small (~65k)

  All three together come to about 290k domains. That works, but one or two lists is plenty.
- **Custom**: your own domains to block, plus an **allowlist** of domains that must never be
  blocked. The allowlist wins, and it covers subdomains too.
- **Settings**: **Start at login** (adds `~/Library/LaunchAgents/com.myadblocker.app.plist`;
  the app starts hidden in the menu bar), **Update blocklists automatically** (every 7 days),
  **Restore original hosts file**, and buttons to open the logs and settings folders.
- **Menu bar icon** (red when on, grey when off): Enable, Disable, Open, Quit. Closing the
  window keeps the app running in the menu bar. Use **Quit** in the menu or **⌘Q** to really
  quit.

### Updating the blocklists

- **Manually:** go to **Blocklists → Update now** (you'll be asked for your password if
  protection is on).
- **Automatically:** in **Settings → Update blocklists automatically**, the lists are
  re-downloaded every 7 days while the app runs. The password prompt appears only if the
  list actually changed.
- **From Terminal:** `.venv/bin/python main.py --update` (also `--enable`, `--disable`,
  `--restore`, `--status`).

### Where things are stored

| What | Where |
|---|---|
| Settings | `~/Library/Application Support/MyAdBlocker/settings.json` |
| Downloaded list cache | `~/Library/Application Support/MyAdBlocker/blocklist_cache.txt` |
| Log | `~/Library/Logs/MyAdBlocker/myadblocker.log` |
| Original hosts backup | `/etc/hosts.myadblocker.bak` |

### Getting your old hosts file back

- In the app: **Settings → Restore original…**
- Or turn protection off, which removes only MyAdBlocker's section.
- As a last resort, in Terminal:

  ```bash
  sudo cp /etc/hosts.myadblocker.bak /etc/hosts
  sudo dscacheutil -flushcache; sudo killall -HUP mDNSResponder
  ```

### Tests

```bash
cd adblocker/desktop-app
.venv/bin/python -m pytest -q
```

The tests check four things:

- **The section writer:** it keeps your own lines, replaces only our section, appends one when
  it's missing, applies the allowlist, preserves CRLF line endings, and refuses damaged markers.
- **The real write path:** backup once, atomic replace, restore, and odd bytes surviving
  unchanged. They run against a temp file, never `/etc/hosts`.
- **The root script and AppleScript quoting:** both are actually executed, unprivileged, in a
  temp folder.
- **The LaunchAgent and the blocklist parser.**

To try the app on a copy of your hosts file (no password needed):

```bash
cp /etc/hosts /tmp/hosts-test
MYADBLOCKER_HOSTS=/tmp/hosts-test .venv/bin/python main.py
```

### Windows (future)

The code is cross-platform. On Windows the app relaunches itself as administrator (UAC) and
uses:

- `C:\Windows\System32\drivers\etc\hosts`
- `ipconfig /flushdns`
- `%APPDATA%\MyAdBlocker`
- a Task Scheduler task (with highest privileges) for start at login

To build it, run **`build.bat`** on a Windows PC to get `dist\MyAdBlocker.exe`. It hasn't been
tested on Windows yet. Windows Defender may flag hosts-file changes as
`SettingsModifier:Win32/HostsFileHijack`. If it does, go to **Windows Security → Virus & threat
protection → Protection history**, open the entry and choose **Allow on device**.

---

## Known limitations

- **Same-domain ads.** Hosts-file blocking works on whole domains. YouTube, Facebook and
  Instagram serve ads from the same domains as their content, so the desktop app can't block
  them without breaking the site. The Chrome extension handles YouTube ads separately.
- **Your own DNS settings can bypass `/etc/hosts`.** Some browsers and features resolve names
  themselves and may skip the hosts file:
  - Firefox's *DNS over HTTPS* in "Max Protection" mode
  - iCloud Private Relay (for Safari)
  - VPN apps and system DNS profiles that send DNS elsewhere

  If blocking seems not to work, check those settings.
- **Menu bar icon not visible?** On a MacBook with a notch, or with a menu bar manager
  (Bartender, Ice, Hidden Bar), the icon may be hidden in the overflow. On recent macOS,
  also check **System Settings → Menu Bar** and make sure MyAdBlocker is allowed.
- **Password prompts.** Every change to `/etc/hosts` needs an admin password. That's
  deliberate: the app never runs as root in the background.
- **Security software.** Some antivirus or "Mac cleaner" tools watch `/etc/hosts` and may
  warn about or undo changes. Allow MyAdBlocker or `/etc/hosts` in that tool. If a write is
  blocked, the app shows a "Permission denied" message and the file stays unchanged.
- **Chrome rule limits.** Chrome caps static rules at 30,000 per extension, so the extension
  uses a subset of EasyList (domain-only rules), not all of it.
- **Stats.** Blocked-request counts use `onRuleMatchedDebug`, which Chrome only provides to
  unpacked (developer-mode) extensions, which is exactly how this one is installed.

---

## Manual steps checklist

1. **Chrome:** `chrome://extensions` → Developer mode → Load unpacked → `adblocker/chrome-extension`.
2. **Build the app:** `cd adblocker/desktop-app && ./build.sh`, then drag
   `dist/MyAdBlocker.app` to /Applications.
3. **First launch:** right-click → **Open** → **Open** (the "unidentified developer" warning).
4. **Turn protection on:** flip the switch and **enter your Mac password** when macOS asks.
5. *(Optional)* **Settings → Start at login**, and allow the menu bar icon if macOS or your
   menu bar manager hides it.
