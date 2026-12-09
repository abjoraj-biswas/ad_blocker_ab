"""
app_main.py: the startup sequence shared by the macOS and Windows apps.

Each app's main.py only prepares its platform (e.g. UAC elevation on
Windows) and then calls `run(platform)`.

Command line (same on both platforms):
  (no options)     open the window plus the menu bar / tray icon
  --background     start hidden in the menu bar / tray (used at login)
  --status | --enable | --disable | --update | --restore
                   headless commands, no window
  --uninstall      undo Snip's changes (hosts section, DNS filter,
                   start at login, Chrome bridge); used by the Windows
                   uninstaller. Statistics (stats.db) are kept.
  --restore-dns    emergency: switch the DNS filter off and give the
                   computer its original DNS settings back
Upgrading from MyAdBlocker (the old name) is automatic: see migration.py.

Started by the system, not by you:
  --dns-service    the DNS filter service (--run-as, --data-dir, --log-dir)
  chrome-extension://…  or --native-host: the Chrome statistics bridge
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import sys

import platform_base

HEADLESS = ("status", "enable", "disable", "update", "restore", "uninstall", "restore_dns")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="Snip", description=platform_base.TAGLINE)
    parser.add_argument("--version", action="version", version=f"Snip {platform_base.APP_VERSION}")
    parser.add_argument("--background", action="store_true", help="start hidden in the tray/menu bar")
    for flag in HEADLESS:
        parser.add_argument(f"--{flag.replace('_', '-')}", dest=flag, action="store_true",
                            help=f"headless: {flag}")
    parser.add_argument("--dns-service", action="store_true", help="run the DNS filter service")
    parser.add_argument("--run-as", help="uid:gid to switch to after opening port 53 (macOS)")
    parser.add_argument("--data-dir", help="settings/statistics folder (DNS service)")
    parser.add_argument("--log-dir", help="log folder (DNS service)")
    # macOS may pass -psn_XXX when launched from Finder; ignore unknown args.
    args, _unknown = parser.parse_known_args(argv)
    return args


def setup_logging(p: platform_base.Platform, filename: str | None = None) -> None:
    path = p.log_dir() / filename if filename else p.log_file()
    handler = logging.handlers.RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3,
                                                   encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if sys.stderr and not getattr(sys, "frozen", False):
        root.addHandler(logging.StreamHandler())

    def excepthook(exc_type, exc, tb):
        logging.getLogger("crash").critical("Unhandled exception", exc_info=(exc_type, exc, tb))
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = excepthook


def run_cli(args: argparse.Namespace) -> int:
    """Headless commands. Returns the process exit code."""
    from controller import Controller
    from ui import friendly_error

    ctrl = Controller()

    def progress(frac, msg=""):
        print(f"\r[{frac:4.0%}] {msg:<60}", end="", flush=True)

    try:
        if args.restore_dns:
            ctrl.set_blocking_method("hosts")
            print("DNS filter off; original DNS settings restored")
        if args.uninstall:
            for line in ctrl.uninstall_cleanup() or ["nothing to clean up"]:
                print(f"Cleanup: {line}")
            return 0
        if args.update:
            r = ctrl.update_blocklists(progress)
            print(f"\nDownloaded {len(r.domains):,} unique domains {r.per_source}")
            for sid, err in r.errors.items():
                print(f"  failed: {sid}: {err}")
        if args.enable:
            print(f"Protection ON: {ctrl.set_protection(True, progress):,} domains blocked")
        if args.disable:
            ctrl.set_protection(False)
            print("Protection OFF")
        if args.restore:
            ctrl.restore_original()
            print("Original hosts file restored")
        st = ctrl.status()
        print(f"Status: {'Protected' if st['protected'] else 'Not protected'} · "
              f"{st['blocked_count']:,} domains · last update: {st['last_update'] or 'never'} · "
              f"hosts: {st['hosts_path']}")
        if st["error"]:
            print(f"Warning: {st['error']}")
        if ctrl.stats:
            life = ctrl.stats.lifetime()
            print(f"Lifetime: {life['total_blocked']:,} blocked since {life['first_use'][:10]} · "
                  f"{life['protected_seconds'] / 3600:,.1f} h protected · {life['days_used']} day{'' if life['days_used'] == 1 else 's'} used")
        return 0
    except Exception as exc:  # noqa: BLE001
        logging.exception("CLI command failed")
        title, msg = friendly_error(exc)
        print(f"\n{title}: {msg}", file=sys.stderr)
        return 1


def _already_running_message() -> None:
    from tkinter import Tk, messagebox
    root = Tk()
    root.withdraw()
    messagebox.showinfo("Snip", "Snip is already running. "
                        "Use its icon in the menu bar or system tray to open it.")
    root.destroy()


def _old_app_running_message() -> None:
    import migration
    from tkinter import Tk, messagebox
    root = Tk()
    root.withdraw()
    messagebox.showwarning("Snip", migration.OLD_RUNNING_MESSAGE)
    root.destroy()


def runs_without_window(argv: list[str]) -> bool:
    """Modes started by Chrome or the system: no window, no elevation prompt."""
    import native_host
    return native_host.is_native_host_call(argv) or "--dns-service" in argv


def run(p: platform_base.Platform, argv: list[str] | None = None) -> int:
    platform_base.install(p)
    full_argv = list(sys.argv if argv is None else [sys.argv[0], *argv])
    args = parse_args(full_argv[1:])
    if args.data_dir:
        os.environ["SNIP_DATA_DIR"] = args.data_dir
    if args.log_dir:
        os.environ["SNIP_LOG_DIR"] = args.log_dir

    import native_host
    if native_host.is_native_host_call(full_argv):
        setup_logging(p, "chrome-bridge.log")
        return native_host.main(p)
    if args.dns_service:
        setup_logging(p, "dns-filter.log")
        import dns_service
        return dns_service.run(p, run_as=args.run_as)

    # Before anything writes to Snip's data folder (logging may create it).
    import migration
    migrated = migration.migrate_data(p)

    setup_logging(p)
    log = logging.getLogger("main")
    log.info("Snip %s starting on %s (hosts=%s)", platform_base.APP_VERSION, p.name, p.hosts_path())
    for line in migrated:
        log.info(line)

    if any(getattr(args, f) for f in HEADLESS):
        return run_cli(args)

    p.prepare_process()  # e.g. DPI awareness: must happen before any window

    import single_instance
    if p.legacy_instance_running():
        log.info("The old MyAdBlocker app is still running; asking the user to quit it")
        _old_app_running_message()
        return 1
    if not p.acquire_instance_lock():
        log.info("Already running; asking it to show its window")
        if not args.background and not single_instance.notify_running(p.data_dir()):
            _already_running_message()
        return 0

    from controller import Controller
    from ui import App

    ctrl = Controller()
    if migration.migrate_autostart(p, ctrl.settings):
        ctrl.save_settings()
    app = App(ctrl, start_hidden=args.background)
    server = single_instance.InstanceServer(p.data_dir())
    try:
        server.start(lambda: app._call_soon(app.show_window))
    except OSError:
        log.warning("Single-instance listener unavailable", exc_info=True)
    try:
        app.mainloop()
    finally:
        server.close()
    log.info("Snip exited")
    return 0
