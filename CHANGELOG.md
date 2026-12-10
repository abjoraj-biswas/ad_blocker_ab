# Changelog

All notable changes to Snip. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and version numbers follow [Semantic Versioning](https://semver.org/).

From 1.4.0 on, the Chrome extension and the desktop apps share one version number. Before that
they were numbered separately, so some entries say which part they are about. Versions 1.1.0 to
1.3.1 were never published as downloads; 1.4.0 contains all of them.

## [1.5.0] - 2026-12-10

### Added
- Check for updates in the desktop apps and the Chrome extension: once a day (can be switched
  off) or with a button, from the releases on GitHub. Every download is checked against its
  SHA-256 checksum.
- Desktop apps: "Update now" downloads and installs the new version and opens Snip again.
  Settings and statistics are backed up first. On a Mac, the old version comes back if the new one
  doesn't start. Optional beta versions.
- Chrome extension: a permanent folder, looked after by the desktop app, so the extension can be
  updated with one click. Its data is backed up first and checked afterwards.
- Chrome extension: an About tab with the version, the release notes, and steps for moving to the
  permanent folder or updating by hand.
- Chrome extension: save all data to a file. Importing it adds to what is there and counts
  nothing twice.

### Changed
- The Chrome extension now makes one network request a day, to api.github.com.


### Added
- Downloads for Chrome, macOS and Windows on the GitHub releases page, with checksums, and a
  portable version for Windows.
- Links to the project page in the Chrome extension's details and in the Windows installer.

### Changed
- One version number for the extension and both apps.
- The project moved to <https://github.com/abjoraj-biswas/snip>.

### Fixed
- The upgrade instructions: the Chrome extension of MyAdBlocker 1.0 has a different ID, so its
  settings move over with Export and Import, not by themselves.

## [1.3.1] - 2026-12-10

Desktop apps.

### Changed
- Statistics chart: round axis values, and clearly different colours for the DNS filter and the
  Chrome extension.
- On a Mac, scrolling follows your fingers exactly.

### Fixed
- Scrolling with the trackpad or mouse wheel could stop working after Shift was pressed in Snip
  and released in another app.

## [1.3.0] - 2026-12-10

Desktop apps 1.3.0 and Chrome extension 1.2.0.

### Changed
- New fonts everywhere: Unbounded for titles and big numbers, Manrope for everything else. They
  replace DM Sans and come with Snip.

### Fixed
- Very long numbers shrink to fit their card.

## [1.2.0] - 2026-12-09

Desktop apps. (For the Chrome extension's 1.2.0, see 1.3.0.)

### Added
- Quick panel: a small window to switch protection on and off from the menu bar or tray.
- Each blocklist shows its number of domains.

### Changed
- New design for every page, with one large power button on the Dashboard.

## [1.1.4] - 2026-12-09

Chrome extension.

### Added
- "Blocked over time" chart on the Stats tab: 7 days, 30 days or 12 months.
- "This page" also shows which site the number is for.

### Changed
- Reset stats also clears the chart history.

### Fixed
- "NaN" and "Invalid Date" on the Stats tab after an update. Damaged counters are repaired.

## [1.1.3] - 2026-12-09

Chrome extension.

### Added
- The allowlist and custom rules show when each domain was added.
- Stats for today, the last page and YouTube ads.
- The power button on the options page.

### Changed
- New design for the options page.

## [1.1.2] - 2026-12-09

Chrome extension.

### Changed
- New popup: a large power button, the status in plain words, and shortcuts to Statistics and
  Settings.

## [1.1.1] - 2026-12-09

Chrome extension.

### Added
- YouTube video ads are removed before they play, also in embedded players. Feed, search and
  Shorts ads are removed too.
- Network rules for YouTube's ad and ad-tracking addresses.

### Fixed
- The Skip button wasn't clicked any more after changes on YouTube's side.

## [1.1.0] - 2026-12-09

### Added
- Desktop apps: lifetime statistics with a chart, top blocked domains, milestones, export and
  import. Stored on your computer only.
- Desktop apps: an optional DNS filter that blocks ads for every app and counts them.
- The Chrome extension sends its counts to the desktop app, without using the network.

### Changed
- MyAdBlocker is now called **Snip**. The desktop apps take over its settings, lists and hosts
  file section.

### Fixed
- The tabs on the Chrome extension's options page.

## [1.0.0] - 2026-12-09

The first version, called MyAdBlocker.

### Added
- Chrome extension: 29,000 blocking rules, hidden ad boxes, YouTube ad skipping, allowlist,
  custom rules, import and export.
- Desktop apps for macOS and Windows that block ad domains for every app through the hosts file.
- One design for the extension and both apps, in light and dark mode.

[1.5.0]: https://github.com/abjoraj-biswas/snip/compare/v1.4.0...v1.5.0
[1.4.0]: https://github.com/abjoraj-biswas/snip/compare/pre...v1.4.0
[1.3.1]: https://github.com/abjoraj-biswas/snip/commit/1c9dd0f
[1.3.0]: https://github.com/abjoraj-biswas/snip/commit/f78e8be
[1.2.0]: https://github.com/abjoraj-biswas/snip/commit/f78e8be
[1.1.4]: https://github.com/abjoraj-biswas/snip/commit/f78e8be
[1.1.3]: https://github.com/abjoraj-biswas/snip/commit/f78e8be
[1.1.2]: https://github.com/abjoraj-biswas/snip/commit/38e4907
[1.1.1]: https://github.com/abjoraj-biswas/snip/commit/38e4907
[1.1.0]: https://github.com/abjoraj-biswas/snip/commit/38e4907
[1.0.0]: https://github.com/abjoraj-biswas/snip/releases/tag/pre
