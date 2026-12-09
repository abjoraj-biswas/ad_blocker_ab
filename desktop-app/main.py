"""
MyAdBlocker: system-wide ad blocking through the hosts file.

  python main.py                 open the window (and the menu bar icon)
  python main.py --background    start hidden in the menu bar (used at login)

Headless commands (no window; handy for scripts and testing):
  python main.py --status | --enable | --disable | --update | --restore

Set MYADBLOCKER_HOSTS=/some/file to work on a copy instead of the real
hosts file (no password needed if that file is writable).
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import sys

import platform_ops


def setup_logging() -> None:
    log_file = platform_ops.log_dir() / "myadblocker.log"
    handler = logging.handlers.RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=3,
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


_lock_handle = None  # keep the lock file open for the life of the process


def acquire_single_instance_lock() -> bool:
    """Return False if another copy of the app is already running."""
    global _lock_handle
    path = platform_ops.data_dir() / "app.lock"
    _lock_handle = open(path, "a+")
    try:
        if platform_ops.IS_WIN:
            import msvcrt
            msvcrt.locking(_lock_handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(_lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def run_cli(args) -> int:
    """Headless commands. Return the process exit code."""
    from controller import Controller
    from ui import friendly_error

    ctrl = Controller()

    def progress(frac, msg=""):
        print(f"\r[{frac:4.0%}] {msg:<60}", end="", flush=True)

    try:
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


def main() -> int:
    parser = argparse.ArgumentParser(description="MyAdBlocker: hosts-file ad blocker")
    parser.add_argument("--background", action="store_true", help="start hidden in the menu bar")
    for flag in ("status", "enable", "disable", "update", "restore"):
        parser.add_argument(f"--{flag}", action="store_true", help=f"headless: {flag}")
    # macOS may pass -psn_XXX when launched from Finder; ignore unknown args.
    args, _unknown = parser.parse_known_args()

    # Windows: the hosts file needs admin rights, so relaunch elevated (UAC).
    if platform_ops.IS_WIN and not platform_ops.is_admin() and not os.environ.get("MYADBLOCKER_HOSTS"):
        platform_ops.relaunch_as_admin_windows()
        return 0

    setup_logging()
    log = logging.getLogger("main")
    log.info("MyAdBlocker starting (hosts=%s)", platform_ops.hosts_path())

    if any((args.status, args.enable, args.disable, args.update, args.restore)):
        return run_cli(args)

    if not acquire_single_instance_lock():
        log.info("Already running; exiting")
        if not args.background:
            from tkinter import Tk, messagebox
            root = Tk()
            root.withdraw()
            messagebox.showinfo("MyAdBlocker", "MyAdBlocker is already running. "
                                "Use its icon in the menu bar to open it.")
            root.destroy()
        return 0

    from controller import Controller
    from ui import App

    app = App(Controller(), start_hidden=args.background)
    app.mainloop()
    log.info("MyAdBlocker exited")
    return 0


if __name__ == "__main__":
    sys.exit(main())
