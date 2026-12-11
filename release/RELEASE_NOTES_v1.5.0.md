**Snip can now update itself.** The Mac and Windows app and the Chrome extension tell you when there's a new version, and install it when you click **Update now**. Your lists, settings and statistics are always kept.

<p>
  <img src="https://raw.githubusercontent.com/abjoraj-biswas/snip/v1.5.0/release/screenshots/v1.5.0/desktop-update.png" alt="The Snip app's Dashboard, saying that a new version is available" width="520">
  <img src="https://raw.githubusercontent.com/abjoraj-biswas/snip/v1.5.0/release/screenshots/v1.5.0/chrome-popup.png" alt="The Chrome extension's popup with an update" width="220">
</p>
<p>
  <img src="https://raw.githubusercontent.com/abjoraj-biswas/snip/v1.5.0/release/screenshots/v1.5.0/chrome-about.png" alt="The Chrome extension's About tab during an update" width="640">
</p>

## What's new

- **Check for updates.** Snip looks for a new version once a day, or when you click the button: in the app under **Settings → Updates**, in Chrome on the new **About** tab. You can switch the daily check off.
- **Update now.** One click downloads the new version, checks it, backs up your data, installs it and opens Snip again. If a new version doesn't start on a Mac, the old one comes back.
- **A permanent folder for the Chrome extension.** The Snip app looks after it, so the extension can be updated with one click too. You move there once: see **Upgrading** below.
- **Save all your data.** On the About tab you can save everything in the extension to a file. Importing it never counts an ad twice.

The check asks GitHub for the newest version number. Nothing about you is sent.

The full list is in the [changelog](https://github.com/abjoraj-biswas/snip/blob/v1.5.0/CHANGELOG.md).

## Downloads

| For | File |
|---|---|
| **Chrome** (version 111 or newer) | [Snip-Chrome-extension-v1.5.0.zip](https://github.com/abjoraj-biswas/snip/releases/download/v1.5.0/Snip-Chrome-extension-v1.5.0.zip) |
| **Mac** with Apple chip (M1 or newer) | [Snip-macOS-v1.5.0.zip](https://github.com/abjoraj-biswas/snip/releases/download/v1.5.0/Snip-macOS-v1.5.0.zip) |
| **Windows** 10 and 11, installer (recommended) | [Snip-Setup-v1.5.0.exe](https://github.com/abjoraj-biswas/snip/releases/download/v1.5.0/Snip-Setup-v1.5.0.exe) |
| **Windows** 10 and 11, without installing | [Snip-Windows-portable-v1.5.0.zip](https://github.com/abjoraj-biswas/snip/releases/download/v1.5.0/Snip-Windows-portable-v1.5.0.zip) |

All downloads, and help with installing, are also on the website: <https://abjoraj-biswas.github.io/snip/>

There's no download for Macs with an Intel chip. You can [build the app yourself](https://github.com/abjoraj-biswas/snip#build-the-app) on one.

## Install

### Chrome
1. Download the zip and unzip it into a folder you'll keep. Chrome runs Snip from that folder.
2. Open `chrome://extensions` and turn on **Developer mode** (top right).
3. Click **Load unpacked** and choose the folder.
4. Click the puzzle piece in the toolbar and pin **Snip**.

### Mac
1. Download the zip, open it, and drag **Snip** into **Applications**.
2. Open Snip. macOS stops it the first time, because the app isn't registered with Apple. Close the message.
3. Go to **System Settings → Privacy & Security**, scroll down and click **Open Anyway**. On macOS 14 or older you can also right-click Snip and choose **Open**.
4. Click the power button and enter your Mac password.

### Windows
1. Run **Snip-Setup-v1.5.0.exe**. If Windows says *"Windows protected your PC"*, click **More info → Run anyway**. It says this because the installer isn't signed.
2. Open Snip, click **Yes** when Windows asks for permission, and click the power button.

**If Windows Defender steps in:** Snip blocks ads by editing a Windows file called *hosts*, and Defender may report that as `HostsFileHijack` and undo it. To allow it, open **Windows Security → Virus & threat protection → Protection history**, choose the item about the hosts file, and click **Actions → Allow on device**. Then turn protection on again.

**Portable version:** unzip it and run `Snip.exe`. Before you delete the folder, turn off protection and **Start with Windows** in Snip.

## Upgrading

### From MyAdBlocker 1.0
- **Mac:** quit MyAdBlocker, then install Snip. Your settings and lists are copied the first time you open it. After that, you can move MyAdBlocker to the Bin.
- **Windows:** run the installer. It replaces MyAdBlocker and keeps your settings and lists.
- **Chrome:** Chrome sees Snip as a new extension, so move your settings yourself:
  1. In MyAdBlocker's settings page, click **Export settings**.
  2. Install Snip, open its settings page, go to **Backup** and import the file. Your lists and your total count come with it.
  3. Remove MyAdBlocker in `chrome://extensions`.

### From an older Snip
Your settings and statistics stay. This is the last time you do it by hand:
1. **Mac and Windows:** quit Snip, then install the new version over the old one and open it.
2. **Chrome:** replace the files in Snip's folder with the new ones and press **↻** on Snip's card in `chrome://extensions`. Don't remove the extension: that deletes its data.
3. **Move the extension to its permanent folder** (needs the Snip app): open Snip's settings page in Chrome, go to **About**, click **Get ready** and follow the steps there.

## Known limitations
- **YouTube may make you wait.** Some videos show a black screen for a while (7 to 35 seconds in our tests) before they start, without an ad. YouTube's servers do this, so Snip can't prevent it. Ads can also come back when YouTube changes its site, until Snip is updated.
- **Ads from the same address as the content.** The app blocks whole addresses, so it can't remove ads that YouTube, Facebook or Instagram send from their own. For YouTube, use the Chrome extension.
- **Secure DNS and VPNs** can go around the app's blocking. If ads still show up, check your browser's "Secure DNS" setting, iCloud Private Relay and your VPN.
- **The apps aren't signed,** which is why Mac and Windows warn you the first time.
- **The Windows app is new.** It's tested automatically, but has hardly been used on real PCs. Please [report](https://github.com/abjoraj-biswas/snip/issues) anything that doesn't work.

## Checksums
To check that a download is complete and unchanged, compare its SHA-256 checksum with this list (also in `SHA256SUMS.txt`). On a Mac, run `shasum -a 256 <file>`. On Windows, run
`Get-FileHash <file>` in PowerShell.

<!-- checksums -->

**Help and full guide:** [github.com/abjoraj-biswas/snip](https://github.com/abjoraj-biswas/snip#readme)
