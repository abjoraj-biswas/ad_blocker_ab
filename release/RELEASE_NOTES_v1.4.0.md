**Snip cuts out ads and trackers.** It's a Chrome extension plus an app for Mac and Windows. Use
one, or both together: the extension cleans up web pages and YouTube, and the app blocks ads in
every browser and app on your computer.

Snip is the new name of **MyAdBlocker**, and this is the first release since version 1.0. It's
private: no account, no tracking, and your statistics never leave your computer.

<p>
  <img src="https://raw.githubusercontent.com/abjoraj-biswas/snip/v1.4.0/release/screenshots/v1.4.0/desktop-dashboard.png" alt="The Snip app's Dashboard with the large power button" width="560">
  <img src="https://raw.githubusercontent.com/abjoraj-biswas/snip/v1.4.0/release/screenshots/v1.4.0/chrome-popup.png" alt="The Chrome extension's popup" width="240">
</p>
<p>
  <img src="https://raw.githubusercontent.com/abjoraj-biswas/snip/v1.4.0/release/screenshots/v1.4.0/chrome-stats.png" alt="The Chrome extension's Stats tab with a chart of blocked ads" width="500">
  <img src="https://raw.githubusercontent.com/abjoraj-biswas/snip/v1.4.0/release/screenshots/v1.4.0/desktop-quick-panel.png" alt="The app's quick panel" width="280">
</p>

## Downloads

| For | File |
|---|---|
| **Chrome** (version 111 or newer) | [Snip-Chrome-extension-v1.4.0.zip](https://github.com/abjoraj-biswas/snip/releases/download/v1.4.0/Snip-Chrome-extension-v1.4.0.zip) |
| **Mac** with Apple chip (M1 or newer) | [Snip-macOS-v1.4.0.zip](https://github.com/abjoraj-biswas/snip/releases/download/v1.4.0/Snip-macOS-v1.4.0.zip) |
| **Windows** 10 and 11, installer (recommended) | [Snip-Setup-v1.4.0.exe](https://github.com/abjoraj-biswas/snip/releases/download/v1.4.0/Snip-Setup-v1.4.0.exe) |
| **Windows** 10 and 11, without installing | [Snip-Windows-portable-v1.4.0.zip](https://github.com/abjoraj-biswas/snip/releases/download/v1.4.0/Snip-Windows-portable-v1.4.0.zip) |

There's no download for Macs with an Intel chip. You can
[build the app yourself](https://github.com/abjoraj-biswas/snip#build-the-app) on one.

## What's new

### Chrome extension
- **YouTube video ads no longer play.** Snip removes them before the video starts, also in
  videos embedded on other sites. Ads in the feed, in search and in Shorts are gone too.
- **New popup** with one big power button, and a button to pause Snip on the site you're on.
- **New settings page** that shows when you added each site to your lists.
- **Blocked over time:** a chart of the last 7 days, 30 days or 12 months.

### Mac and Windows app
- **Lifetime statistics:** everything blocked since you started, protected time, and the most
  blocked domains.
- **Quick panel:** switch protection on or off from the menu bar or the system tray.
- **DNS filter (optional):** another way of blocking that also counts ads in every app. You'll
  find it under Settings → Blocking method.
- **Works together with the extension:** ads blocked in Chrome are added to the app's statistics.

### Design
- **One new look** for the extension and the apps, in light and dark mode.
- **New fonts** that are easier to read, and big numbers that always fit.

The full list is in the [changelog](https://github.com/abjoraj-biswas/snip/blob/v1.4.0/CHANGELOG.md).

## Install

### Chrome
1. Download the zip and unzip it into a folder you'll keep. Chrome runs Snip from that folder.
2. Open `chrome://extensions` and turn on **Developer mode** (top right).
3. Click **Load unpacked** and choose the folder.
4. Click the puzzle piece in the toolbar and pin **Snip**.

### Mac
1. Download the zip, open it, and drag **Snip** into **Applications**.
2. Open Snip. macOS stops it the first time, because the app isn't registered with Apple. Close
   the message.
3. Go to **System Settings → Privacy & Security**, scroll down and click **Open Anyway**. On
   macOS 14 or older you can also right-click Snip and choose **Open**.
4. Click the power button and enter your Mac password.

### Windows
1. Run **Snip-Setup-v1.4.0.exe**. If Windows says *"Windows protected your PC"*, click
   **More info → Run anyway**. It says this because the installer isn't signed.
2. Open Snip, click **Yes** when Windows asks for permission, and click the power button.

**If Windows Defender steps in:** Snip blocks ads by editing a Windows file called *hosts*, and
Defender may report that as `HostsFileHijack` and undo it. To allow it, open **Windows Security →
Virus & threat protection → Protection history**, choose the item about the hosts file, and click
**Actions → Allow on device**. Then turn protection on again.

**Portable version:** unzip it and run `Snip.exe`. Before you delete the folder, turn off
protection and **Start with Windows** in Snip.

## Upgrading

### From MyAdBlocker 1.0
- **Mac:** quit MyAdBlocker, then install Snip. Your settings and lists are copied the first time
  you open it. After that, you can move MyAdBlocker to the Bin.
- **Windows:** run the installer. It replaces MyAdBlocker and keeps your settings and lists.
- **Chrome:** Chrome sees Snip as a new extension, so move your settings yourself:
  1. In MyAdBlocker's settings page, click **Export settings**.
  2. Install Snip, open its settings page, go to **Backup** and import the file. Your lists and
     your total count come with it.
  3. Remove MyAdBlocker in `chrome://extensions`.

### From an older Snip
Your settings and statistics stay.
- **Mac and Windows:** quit Snip, then install the new version over the old one.
- **Chrome:** replace the files in Snip's folder with the new ones and press **↻** on Snip's card
  in `chrome://extensions`. Don't remove the extension first: that deletes its settings.

## Known limitations
- **YouTube may make you wait.** Some videos show a black screen for a while (7 to 35 seconds in
  our tests) before they start, without an ad. YouTube's servers do this, so Snip can't prevent it. Ads
  can also come back when YouTube changes its site, until Snip is updated.
- **Ads from the same address as the content.** The app blocks whole addresses, so it can't
  remove ads that YouTube, Facebook or Instagram send from their own. For YouTube, use the
  Chrome extension.
- **Secure DNS and VPNs** can go around the app's blocking. If ads still show up, check your
  browser's "Secure DNS" setting, iCloud Private Relay and your VPN.
- **The apps aren't signed,** which is why Mac and Windows warn you the first time.
- **The Windows app is new.** It's tested automatically, but has hardly been used on real PCs. Please
  [report](https://github.com/abjoraj-biswas/snip/issues) anything that doesn't work.

## Checksums
To check that a download is complete and unchanged, compare its SHA-256 checksum with this list
(also in `SHA256SUMS.txt`). On a Mac, run `shasum -a 256 <file>`. On Windows, run
`Get-FileHash <file>` in PowerShell.

<!-- checksums -->

**Help and full guide:** [github.com/abjoraj-biswas/snip](https://github.com/abjoraj-biswas/snip#readme)
