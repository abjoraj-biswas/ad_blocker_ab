# MyAdBlocker

A personal ad blocker: a Chrome extension plus a desktop app for **macOS** and **Windows**.

| Part | What it blocks | How |
|---|---|---|
| **`chrome-extension/`** | Ads, trackers, leftover ad boxes, YouTube video ads, in Chrome | Manifest V3 `declarativeNetRequest` rules, cosmetic CSS, a YouTube script |
| **Desktop app** (`desktop-mac/`, `desktop-windows/`) | Ad/tracker domains for **every app and browser** on the computer | A managed section of the system hosts file |

### Folder layout

```
adblocker/
  chrome-extension/   the Chrome extension
  design/             tokens.json + build-tokens.js (one theme for everything)
  logo/               the logo artwork, all sizes
  desktop-shared/     ALL desktop app logic, used by both apps:
                        hosts_manager.py  the marked hosts-file section (pure, tested)
                        blocklists.py     download + parse + merge the lists
                        controller.py     what the UI and the CLI call
                        settings.py, fonts.py, theme.py (generated), ui.py
                        platform_base.py  the OS interface the UI/controller talk to
                        app_main.py       startup + command line, shared by both apps
                        status_icon.py, single_instance.py, iconkit.py
                        assets/           DM Sans fonts, mark.png, icon.png
                        tests/            run on any OS
  desktop-mac/        main.py, platform_mac.py, menubar.py, make_icons.py,
                      build.sh, MyAdBlocker.spec, requirements.txt, tests/
  desktop-windows/    main.py, platform_windows.py, tray.py, make_icons.py,
                      build.bat, MyAdBlocker.spec, requirements.txt,
                      installer/MyAdBlocker.iss, tests/
  .github/workflows/  build-windows.yml, build-mac.yml (GitHub Actions)
```

Each app's `main.py` is a few lines: it makes `../desktop-shared` importable (when run from
source), installs its platform (`MacPlatform` / `WindowsPlatform`) and starts the shared app.
The UI and controller only ever talk to the `Platform` interface, never to OS-specific code.
Each `MyAdBlocker.spec` bundles `desktop-shared` and its assets, so each built app is
self-contained.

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
| `design/build-tokens.js` | Generates `chrome-extension/styles/tokens.css` and `desktop-shared/theme.py` from the tokens. |
| `chrome-extension/styles/components.css` | Shared extension components: toggle, pill, stat card, buttons, inputs, list rows. |
| `chrome-extension/fonts/`, `desktop-shared/assets/fonts/` | DM Sans, bundled locally (SIL Open Font License, see `OFL.txt`). No web fonts. |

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
`node chrome-extension/scripts/generate-icons.js` and `make_icons.py` in `desktop-mac/` or
`desktop-windows/` (`build.sh` / `build.bat` run it for you).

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

## 2. Desktop app: how it works (both platforms)

The app adds this block to the end of the hosts file and never changes any line outside it:

```
# >>> MyAdBlocker START
# Managed by MyAdBlocker. Do not edit by hand; changes are overwritten.
0.0.0.0 ads.example.com
…
# >>> MyAdBlocker END
```

- The first time it writes, it backs up the original to `hosts.myadblocker.bak` next to the
  hosts file.
- Every write is atomic (temp file in the same folder, then a rename), then read back to check
  that security software didn't silently undo it, then the DNS cache is flushed.
- If the markers are ever damaged (a START with no END, say), the app refuses to write and
  tells you.
- Same features, UI and theme on both platforms:
  - Dashboard, Blocklists (StevenBlack, AdGuard DNS, OISD small), Custom block list and
    allowlist (the allowlist wins), Settings (start at login, auto-update every 7 days,
    restore original, appearance).
  - A menu bar (Mac) / system tray (Windows) icon with Enable, Disable, Open and Quit; it's in
    colour when on and grey when off. Closing the window keeps the app running there.
  - Only one copy runs. Opening it again brings the existing window to the front.
- Command line (both platforms): `--status`, `--enable`, `--disable`, `--update`, `--restore`,
  and `--background` (start hidden; used at login).

---

## 3. macOS app (`desktop-mac/`)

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
generates the icons, builds **`desktop-mac/dist/MyAdBlocker.app`** from `MyAdBlocker.spec` and
ad-hoc signs it. Drag it to **/Applications**. (GitHub Actions also builds it: see section 5.)

**First launch: "unidentified developer".** The app isn't notarized (that needs a paid Apple
Developer account). **Right-click (or Control-click) the app → Open → Open.** If you still get
a warning, go to **System Settings → Privacy & Security** and click **Open Anyway**. Only once.

### Where things are stored (macOS)

| What | Where |
|---|---|
| Hosts file / backup | `/etc/hosts` / `/etc/hosts.myadblocker.bak` |
| Settings + list cache | `~/Library/Application Support/MyAdBlocker/` |
| Log | `~/Library/Logs/MyAdBlocker/myadblocker.log` |
| Start at login | `~/Library/LaunchAgents/com.myadblocker.app.plist` |

### Getting your old hosts file back (macOS)

In the app: **Settings → Restore original…**, or just turn protection off (removes only our
section). Last resort, in Terminal:

```bash
sudo cp /etc/hosts.myadblocker.bak /etc/hosts
sudo dscacheutil -flushcache; sudo killall -HUP mDNSResponder
```

---

## 4. Windows app (`desktop-windows/`)

**How it differs from the Mac app:**

- **Admin rights:** the built `MyAdBlocker.exe` asks for administrator rights (UAC) when it
  starts, because it writes `C:\Windows\System32\drivers\etc\hosts`. When run from source
  without admin rights, it relaunches itself through the UAC prompt.
- **Writing:** temp file + `os.replace`. If the hosts file has the **read-only** attribute, the
  app clears it, writes, and puts it back (even if the write fails).
- **DNS:** `ipconfig /flushdns`, run hidden.
- **Start with Windows:** a Task Scheduler task called **MyAdBlocker** that runs at sign-in
  "with highest privileges", so there's no UAC prompt at every boot. Turning the setting off
  deletes the task.
- **Look:** DM Sans is loaded privately for the app (falls back to Segoe UI); the window follows
  the Windows light/dark setting, including a dark title bar; it's sharp on high-DPI screens.

### Where things are stored (Windows)

| What | Where |
|---|---|
| Hosts file / backup | `C:\Windows\System32\drivers\etc\hosts` / `hosts.myadblocker.bak` next to it |
| Settings + list cache | `%APPDATA%\MyAdBlocker\` |
| Log | `%LOCALAPPDATA%\MyAdBlocker\logs\myadblocker.log` |
| Start with Windows | Task Scheduler → Task Scheduler Library → **MyAdBlocker** |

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
   builds **`desktop-windows\dist\MyAdBlocker\MyAdBlocker.exe`** (windowed, `--uac-admin`).
4. *(Optional) installer:* install [Inno Setup 6](https://jrsoftware.org/isdl.php), then:

   ```bat
   "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\MyAdBlocker.iss
   ```

   → `desktop-windows\installer\Output\MyAdBlocker-Setup.exe`

Run from source instead: `cd adblocker\desktop-windows`, `py -3 -m venv .venv`,
`.venv\Scripts\python -m pip install -r requirements.txt`, `.venv\Scripts\python main.py`.

### Option B: let GitHub build it (no Windows PC needed to build)

Push the repo to GitHub. The **Build Windows app** workflow (`.github/workflows/build-windows.yml`)
runs on every push, or by hand from **Actions → Build Windows app → Run workflow**. It runs the
tests, builds with PyInstaller, smoke-tests the `.exe` on a copy of the hosts file, builds the
installer with Inno Setup, and uploads **MyAdBlocker-Setup.exe**. Download it from the run's
page under **Artifacts** (it comes zipped; unzip it).

### Install on Windows

1. Run **MyAdBlocker-Setup.exe**. Windows SmartScreen may say *"Windows protected your PC"*
   because the installer isn't code-signed: click **More info → Run anyway**.
2. Choose whether you want a desktop shortcut. You get a Start Menu entry either way.
3. Start MyAdBlocker and click **Yes** in the UAC prompt (every launch, except when it starts
   automatically at sign-in).
4. Flip the switch on. The icon lives in the system tray (it may be under the **^** overflow
   arrow; drag it onto the taskbar to keep it visible). Left-click it to open the window.

### Uninstall on Windows

**Settings → Apps → Installed apps → MyAdBlocker → Uninstall** (or the Start Menu's
*Uninstall MyAdBlocker*). The uninstaller:

- closes the app,
- runs `MyAdBlocker.exe --uninstall`, which **removes MyAdBlocker's section** from the hosts file.
  That gives you back your original file, while keeping any lines you added yourself since.
  If the markers were damaged, it restores the original from `hosts.myadblocker.bak` instead.
- deletes the **MyAdBlocker** start-up task and flushes the DNS cache.

It leaves `%APPDATA%\MyAdBlocker` (your settings) and the backup file, in case you reinstall.
Delete them by hand if you want them gone.

### Windows Defender (important)

Windows Defender often treats *any* program that edits the hosts file as suspicious and may
report **`SettingsModifier:Win32/HostsFileHijack`**, then undo the change. MyAdBlocker reads the
file back after every write, so if that happens you get a clear message instead of a false
"Protected". To allow it:

1. Open **Windows Security → Virus & threat protection → Protection history**.
2. Open the blocked item about the hosts file and choose **Actions → Allow on device**,
   **or** go to **Virus & threat protection settings → Exclusions → Add or remove exclusions →
   Add an exclusion → File** and choose `C:\Windows\System32\drivers\etc\hosts`.
3. Turn protection on again in MyAdBlocker.

Other antivirus programs have similar "allow" or "exclusion" settings.

### Getting your old hosts file back (Windows)

In the app: **Settings → Restore original…**, or turn protection off. Last resort, in a
Command Prompt opened **as administrator**:

```bat
copy /Y C:\Windows\System32\drivers\etc\hosts.myadblocker.bak C:\Windows\System32\drivers\etc\hosts
ipconfig /flushdns
```

---

## 5. Tests and CI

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
- **macOS:** the root script and AppleScript quoting (actually executed, unprivileged, in a temp
  folder), the cancelled password prompt, the LaunchAgent, font registration.
- **Windows (mocked):** paths, the read-only attribute (cleared, then restored, even on
  failure), `ipconfig /flushdns` with `CREATE_NO_WINDOW`, the `schtasks` arguments and task XML,
  the UAC relaunch logic, the mutex, fonts, DPI, the dark title bar and the Defender message.

Try either app on a **copy** of the hosts file (no password or admin needed):

```bash
cp /etc/hosts /tmp/hosts-test
MYADBLOCKER_HOSTS=/tmp/hosts-test .venv/bin/python main.py
```

**GitHub Actions** (`.github/workflows/`), on every push and by hand (*Run workflow*):

- `build-windows.yml` (windows-latest): tests → PyInstaller → Inno Setup → artifact
  **MyAdBlocker-Setup**.
- `build-mac.yml` (macos-latest): `build.sh` (tests included) → artifact **MyAdBlocker-mac**
  (`MyAdBlocker-mac.zip`). Same "unidentified developer" step on first launch.

---

## Known limitations

- **Same-domain ads.** Hosts-file blocking works on whole domains. YouTube, Facebook and
  Instagram serve ads from the same domains as their content, so the desktop app can't block
  them without breaking the site. The Chrome extension handles YouTube ads separately.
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
- **Windows: command line output.** `MyAdBlocker.exe` is a windowed app, so `--status` etc. run
  but print nothing in a console. Use `python main.py --status` from source to see output.
- **Windows: big lists.** With all three lists (~290k domains), Windows' DNS Client service can
  get slow with a very large hosts file. One or two lists is plenty.
- **Not tested on real Windows yet** in this repo's history: the Windows code was written on a
  Mac and checked with mocked tests; the first real check is the GitHub Actions run and your PC.
- **Chrome rule limits.** Chrome caps static rules at 30,000 per extension, so the extension uses
  a subset of EasyList (domain-only rules).
- **Stats.** Blocked-request counts use `onRuleMatchedDebug`, which Chrome only provides to
  unpacked (developer-mode) extensions, which is how this one is installed.

---

## Manual steps checklist

1. **Chrome:** `chrome://extensions` → Developer mode → Load unpacked → `adblocker/chrome-extension`.
2. **Mac app:** `cd adblocker/desktop-mac && ./build.sh`, drag `dist/MyAdBlocker.app` to
   /Applications, right-click → **Open** the first time, flip the switch, enter your password.
3. **Windows app:** get `MyAdBlocker-Setup.exe` (GitHub Actions artifact, or `build.bat` + Inno
   Setup on a PC), run it (SmartScreen: **More info → Run anyway**), click **Yes** in the UAC
   prompt, flip the switch. If Defender blocks it, allow it as described above.
4. *(Optional)* **Settings → Start at login / Start with Windows.**
