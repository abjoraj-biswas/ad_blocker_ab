# MyAdBlocker v1.0.0

The first release of MyAdBlocker, a private ad blocker for Chrome, macOS and Windows.

It has two parts, and they work best together:

- **Chrome extension:** blocks ads and trackers in Chrome, hides leftover ad boxes, and skips YouTube video ads.
- **Desktop app (macOS and Windows):** blocks ad and tracker domains for **every browser and app** on your computer, using the system hosts file.

No accounts, no analytics, no outside servers. The only network requests are blocklist downloads, which happen when you ask for them (or every 7 days, if you turn on automatic updates).

---

## Downloads

| File | For |
|---|---|
| `MyAdBlocker-chrome-extension-v1.0.0.zip` | Chrome (load it in developer mode, see below) |
| `MyAdBlocker-mac.zip` | macOS (Apple Silicon and Intel*) |
| `MyAdBlocker-Setup.exe` | Windows 10 and 11 |

\*The Mac build runs on the architecture of the machine it was built on.

---

## What's new

### Chrome extension
- **29,000 blocking rules:** a hand-picked list plus the domain rules from EasyList, using Chrome's Manifest V3 `declarativeNetRequest`.
- **YouTube:** clicks *Skip ad*, mutes and speeds through video ads, then puts your volume and speed back. Also hides banner, overlay and feed ads.
- **Cosmetic filtering:** hides empty ad boxes left on the page, including ones that load later.
- **Popup:** on/off switch, ads blocked on this page and all time, and **Pause on this site**.
- **Settings page:** allowlist, your own block rules, import/export of settings, and stats.
- **Badge:** the toolbar icon shows how many requests were blocked on the current tab.

### Desktop app (macOS and Windows)
- **System-wide blocking** through a clearly marked section of the hosts file. Nothing outside that section is ever touched.
- **Three public blocklists** to choose from: StevenBlack Unified hosts, AdGuard DNS filter, and OISD small. They're merged and de-duplicated.
- **Your own rules:** an "Always block" list, and a "Never block" list that always wins.
- **Safe by design:** a backup of your original hosts file is made before the first change, every write is atomic, and **Restore original** is one click away.
- **Automatic updates** of the blocklists every 7 days (optional).
- **Menu bar icon (Mac) / system tray icon (Windows)** to turn protection on or off without opening the window.
- **Start at login** (optional).
- **macOS:** asks for your password with the normal macOS prompt, and never runs as root in the background.
- **Windows:** a normal installer and uninstaller. Uninstalling removes MyAdBlocker's section from the hosts file and the start-up task.

### Design
- **New logo** ("The Cut") and one shared look across the extension and both apps: the same colours, the DM Sans font, the same toggle, buttons and wording.
- **Light and dark mode** follow your system. The desktop app can also be set to always use light or dark.

---

## Install

### Chrome extension
1. Download and unzip `MyAdBlocker-chrome-extension-v1.0.0.zip`.
2. Open `chrome://extensions` and turn on **Developer mode** (top right).
3. Click **Load unpacked** and select the unzipped folder.
4. Pin the extension from the puzzle-piece menu so the icon is always visible.

### macOS
1. Download and unzip `MyAdBlocker-mac.zip`, then drag **MyAdBlocker.app** into **Applications**.
2. The first time, **right-click the app → Open → Open**. macOS warns about an unidentified developer because the app isn't notarized.
3. Turn protection on and enter your Mac password when asked.

### Windows
1. Run `MyAdBlocker-Setup.exe`. If SmartScreen says *"Windows protected your PC"*, click **More info → Run anyway** (the installer isn't code-signed).
2. Start MyAdBlocker, click **Yes** in the admin prompt, and turn protection on.
3. If **Windows Defender** blocks the change (`HostsFileHijack`), allow it in **Windows Security → Virus & threat protection → Protection history**, then turn protection on again. The README has the full steps.

---

## Known limitations
- **Same-domain ads:** the desktop app blocks whole domains, so it can't block ads that YouTube, Facebook or Instagram serve from their own domains. Use the Chrome extension for YouTube.
- **Secure DNS / VPNs:** Chrome's "Secure DNS", iCloud Private Relay or a VPN can bypass the hosts file. Check those settings if blocking doesn't seem to work.
- **Not signed:** the Mac app isn't notarized and the Windows installer isn't code-signed, so both show a warning the first time you open them.
- **Windows:** the app asks for admin rights each time you start it by hand. Starting at sign-in doesn't ask.
- **Windows:** the Windows app has been tested with automated tests and GitHub's Windows build machines. This is its first release on real PCs, so please report anything that doesn't work.
- **Chrome stats** use a developer-mode feature, which is why the extension is installed with **Load unpacked**.

---

**Full setup guide:** see the [README](https://github.com/abjoraj-biswas/ad_blocker_ab#readme).
