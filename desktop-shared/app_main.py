"""
app_main.py: the startup sequence shared by the macOS and Windows apps.

Each app's main.py only prepares its platform (e.g. UAC elevation on
Windows) and then calls `run(platform)`.

Command line (same on both platforms):
  (no options)     open the window plus the menu bar / tray icon
  --background     start hidden in the menu bar / tray (used at login)
  --status | --enable | --disable | --update | --restore
                   headless commands, no window
  --uninstall      undo MyAdBlocker's changes (hosts section, start at
                   login); used by the Windows uninstaller
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import sys

import platform_base

HEADLESS = ("status", "enable", "disable", "update", "restore", "uninstall")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="MyAdBlocker", description="Hosts-file ad blocker")
    parser.add_argument("--background", action="store_true", help="start hidden in the tray/menu bar")
    for flag in HEADLESS:
        parser.add_argument(f"--{flag}", action="store_true", help=f"headless: {flag}")
    # macOS may pass -psn_XXX when launched from Finder; ignore unknown args.
    args, _unknown = parser.parse_known_args(argv)
    return args


def setup_logging(p: platform_base.Platform) -> None:
    handler = logging.handlers.RotatingFileHandler(p.log_file(), maxBytes=1_000_000, backupCount=3,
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
    messagebox.showinfo("MyAdBlocker", "MyAdBlocker is already running. "
                        "Use its icon in the menu bar or system tray to open it.")
    root.destroy()


def run(p: platform_base.Platform, argv: list[str] | None = None) -> int:
    platform_base.install(p)
    args = parse_args(argv)
    setup_logging(p)
    log = logging.getLogger("main")
    log.info("MyAdBlocker starting on %s (hosts=%s)", p.name, p.hosts_path())

    if any(getattr(args, f) for f in HEADLESS):
        return run_cli(args)

    p.prepare_process()  # e.g. DPI awareness: must happen before any window

    import single_instance
    if not p.acquire_instance_lock():
        log.info("Already running; asking it to show its window")
        if not args.background and not single_instance.notify_running(p.data_dir()):
            _already_running_message()
        return 0

    from controller import Controller
    from ui import App

    app = App(Controller(), start_hidden=args.background)
    server = single_instance.InstanceServer(p.data_dir())
    try:
        server.start(lambda: app._call_soon(app.show_window))
    except OSError:
        log.warning("Single-instance listener unavailable", exc_info=True)
    try:
        app.mainloop()
    finally:
        server.close()
    log.info("MyAdBlocker exited")
    return 0
