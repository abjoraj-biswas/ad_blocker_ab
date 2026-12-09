# Snip v1.1.0

**Snip: cut out ads and trackers.**

MyAdBlocker has a new name: **Snip**. Same app, same logo (the cut circle), same privacy: no
accounts, no analytics, nothing uploaded. Upgrading keeps all your settings, lists and
statistics (see *Upgrading from MyAdBlocker* below).

---

## Downloads

| File | For |
|---|---|
| `Snip-chrome-extension-v1.1.0.zip` | Chrome (load it in developer mode) |
| `Snip-mac.zip` | macOS (from the **Snip-mac** GitHub Actions artifact) |
| `Snip-Setup.exe` | Windows 10 and 11 (from the **Snip-Setup** GitHub Actions artifact) |

---

## What's new

### New name: Snip
- The Chrome extension, the macOS app and the Windows app are now called **Snip** everywhere:
  window titles, the menu bar and tray menus ("Open Snip", "Quit Snip"), dialogs, the installer
  and the Start Menu.
- The apps are now `Snip.app` (bundle id `com.snip.desktop`) and `Snip.exe`.

### Lifetime statistics (desktop app)
- A new **Statistics** page: everything blocked since you first used the app, protected time,
  days used, and a chart for 24 hours / 7 days / 30 days / 1 year / All time (grouped by hour,
  day, week or month automatically).
- **Top blocked domains**, including an "All time" view.
- Small **milestone** notes on the Dashboard ("10,000 ads and trackers blocked…").
- Stored in one SQLite file **on this computer only**, never uploaded and never deleted
  automatically. It's backed up once a day, checked at every start, and kept when you uninstall.
- **Settings → Statistics:** export (CSV + JSON), import (merges without double counting), open
  the folder, and reset (you type RESET to confirm).
- Counts come from the optional new **DNS filter** (every app on the computer, see below) and
  from the **Chrome extension**, which sends its counts to the app over Chrome's native
  messaging (a local pipe, no network).

### Optional DNS filter (desktop app)
- **Settings → Blocking method → DNS filter** runs a small DNS server on `127.0.0.1` that blocks
  ad domains for every app *and counts them*. Your DNS settings are only changed once the filter
  answers, and switching back restores them exactly. The hosts-file method stays the default.

### Chrome extension: Settings page tabs fixed
- The sidebar on the Settings page (Allowlist, Custom rules, Stats, Backup) now works as real
  tabs. Before, on a large screen nothing visibly happened when you clicked an item and the
  highlight stayed on Allowlist. Now one section shows at a time, the highlight follows your
  click, the heading shows the section's name, links like `options.html#stats` open that tab,
  and the browser's back/forward buttons work. It also works with the keyboard (arrow keys,
  Enter, Space).
- Exported settings are now called `snip-settings-YYYY-MM-DD.json`.

---

## Upgrading from MyAdBlocker

Nothing is lost, and the hosts file never ends up with two sections.

- **Hosts file:** a section with the old `# >>> MyAdBlocker START/END` markers is recognised. The
  next change replaces it with a single `# >>> Snip` section in one atomic write. Turning
  protection off, *Restore original* and uninstalling remove an old-style section too.
- **Hosts backup:** the new name is `hosts.snip.bak`. If only `hosts.myadblocker.bak` exists,
  it's copied to the new name (the old file is kept) and *Restore original* uses it.
- **Settings and statistics:** on first start, Snip copies `settings.json`, the blocklist cache
  and any statistics from the old `MyAdBlocker` folder to the new `Snip` folder
  (macOS `~/Library/Application Support/`, Windows `%APPDATA%\`). The old folder is left as it
  was and the log lists what was copied.
- **Start at login:** if it was on, MyAdBlocker's LaunchAgent / scheduled task is replaced by
  Snip's.
- **If MyAdBlocker is still running,** Snip asks you to quit it first.
- **macOS:** if `MyAdBlocker.app` is still in Applications, Snip says once that it can go to
  the Bin.
- **Windows:** `Snip-Setup.exe` upgrades the old install instead of installing next to it (same
  AppId, one entry in *Installed apps*). It closes MyAdBlocker and removes its program folder and
  Start Menu/desktop shortcuts. Snip installs to `C:\Program Files\Snip`.
- **Chrome extension:** reload it in `chrome://extensions`; the folder and extension ID stay the
  same, so the allowlist, custom rules and counters carry over. Old `myadblocker-settings-*.json`
  files still import.
- `SNIP_HOSTS` replaces `MYADBLOCKER_HOSTS` (the old variable still works for now).

### Steps
1. **Chrome:** `chrome://extensions` → press ↻ on the extension's card. It now says **Snip**.
2. **macOS:** build or download `Snip.app`, move it to /Applications, quit MyAdBlocker (menu bar
   icon → Quit), open Snip (right-click → Open the first time). Then move `MyAdBlocker.app` to
   the Bin.
3. **Windows:** run `Snip-Setup.exe`. It replaces MyAdBlocker.

---

## Known limitations
- Same as v1.0.0 (same-domain ads such as YouTube need the extension; Secure DNS, iCloud
  Private Relay and VPNs can bypass both the hosts file and the DNS filter).
- With the hosts-file method, only the Chrome extension's blocks can be counted; switch to the
  DNS filter to count every app.
- The apps aren't notarized or code-signed, so macOS and Windows show the usual
  "unidentified developer" / SmartScreen warning the first time.
