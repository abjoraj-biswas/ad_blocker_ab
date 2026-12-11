"""
update_ui.py: everything about updates in the window: the banner on the
Dashboard and in the quick panel, the "What's new" dialog, and the Updates
card in Settings. The work itself is in updater.py and the controller.
"""
from __future__ import annotations

import logging
import tkinter as tk
import webbrowser
from datetime import datetime
from tkinter import messagebox

import customtkinter as ctk

import platform_base
import theme as T
import updater
import widgets as W
from widgets import Card, PillButton, WrapLabel, font

log = logging.getLogger(__name__)

FIRST_CHECK_MS = 6000
TICK_MS = 30 * 60 * 1000  # looks at the clock; GitHub is asked once a day


class UpdateBanner(Card):
    """"Snip 1.6.0 is available" with What's new, Later and Update now."""

    def __init__(self, master, updates: "Updates", narrow: bool = False, **kw):
        super().__init__(master, fill=T.SIGNAL_SOFT, border=T.SIGNAL_SOFT, **kw)
        self.label = ctk.CTkLabel(self, text="", font=font(13, "bold"), text_color=T.SIGNAL_INK, height=20)
        row = ctk.CTkFrame(self, fg_color="transparent")
        size = {"width": 0, "height": 32, "size": 12}
        self.notes = PillButton(row, "What's new", updates.show_notes, kind="text", **size)
        self.later = PillButton(row, "Later", updates.later, kind="text", **size)
        self.now = PillButton(row, "Update now", updates.update_now, kind="primary", **size)
        for b in (self.notes, self.later, self.now):
            b.pack(side="left", padx=(0, 0 if b is self.now else 4))
        if narrow:
            self.label.pack(pady=(10, 2), padx=12)
            row.pack(pady=(0, 10), padx=8)
        else:
            self.label.pack(side="left", padx=(20, 8), pady=12)
            row.pack(side="right", padx=(0, 12), pady=10)

    def set(self, version: str, busy: bool) -> None:
        self.label.configure(text=f"Snip {version} is available")
        self.now.configure(state="disabled" if busy else "normal")


class NotesDialog(ctk.CTkToplevel):
    """The release notes as plain text."""

    def __init__(self, master, release: updater.Release, on_update):
        super().__init__(master, fg_color=T.BG)
        self.title(f"What's new in Snip {release.version}")
        self.geometry("560x520")
        self.minsize(420, 320)
        self.transient(master)
        S = T.SPACE
        ctk.CTkLabel(self, text=f"What's new in Snip {release.version}", font=font(T.FONT_SIZE["title"], "bold"),
                     text_color=T.INK, anchor="w").pack(fill="x", padx=S[5], pady=(S[5], S[3]))
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(side="bottom", pady=(S[4], S[5]))
        PillButton(row, "Close", self.destroy, width=150).pack(side="left", padx=(0, S[3]))

        def update():
            self.destroy()
            on_update()
        PillButton(row, "Update now", update, kind="primary", width=150).pack(side="left")
        self.text = W.TextCard(self, font(13))
        self.text.box.configure(wrap="word")
        self.text.insert("1.0", updater.plain_notes(release.notes) or "This release has no notes.")
        self.text.box.configure(state="disabled")
        self.text.pack(fill="both", expand=True, padx=S[5])
        self.bind("<Escape>", lambda e: self.destroy())
        self.after(50, self._front)

    def _front(self):
        try:
            self.lift()
            self.focus_force()
        except tk.TclError:
            pass


class Updates:
    """Owned by the App window; every method runs on the Tk thread."""

    def __init__(self, app) -> None:
        self.app, self.ctrl, self.P = app, app.ctrl, app.P
        self.banner: UpdateBanner | None = None
        self.checking = False
        self._problem = ""

    def start(self) -> None:
        """Once the window runs: finish an update, then check now and then."""
        self.app.after(700, self._started)
        self.app.after(FIRST_CHECK_MS, self._tick)

    def _started(self) -> None:
        try:
            note = updater.mark_started(self.P.data_dir())
        except OSError:
            log.exception("Couldn't finish the update")
            return
        if note:
            log.info(note)
            self.ctrl.updater.cleanup()
            self.app._done(note)

    def _tick(self) -> None:
        if self.ctrl.settings["check_updates"] and self.ctrl.updater.due():
            self.check(quiet=True)
        self.app.after(TICK_MS, self._tick)

    # ---- checking ----------------------------------------------------------
    def check(self, quiet: bool = False) -> None:
        """Ask GitHub in the background. Doesn't block other tasks."""
        if self.checking:
            return
        self.checking, self._problem = True, ""
        self.refresh()

        def work():
            problem = ""
            try:
                self.ctrl.updater.check(bool(self.ctrl.settings["beta_updates"]))
            except updater.UpdateError as exc:
                problem = str(exc)
                log.info("Update check: %s", exc)
            except Exception:  # noqa: BLE001 (e.g. the disk is full)
                log.exception("Update check failed")
                problem = "The check didn't work. Details are in the log."
            self.app._call_soon(self._checked, problem, quiet)
        import threading
        threading.Thread(target=work, name="update-check", daemon=True).start()

    def _checked(self, problem: str, quiet: bool) -> None:
        self.checking, self._problem = False, "" if quiet else problem
        if not quiet:
            if not problem and self.ctrl.available_update():
                self.ctrl.show_update_again()  # asked for it: undo an earlier "Later"
            self.app._say("")
        self.refresh()

    def status_text(self) -> str:
        if self.checking:
            return "Checking…"
        at = self.ctrl.updater.last_checked()
        from ui import relative_time
        when = "Last checked: " + relative_time(datetime.fromtimestamp(at).isoformat() if at else None).lower() + "."
        if self._problem:
            return f"{self._problem} {when}"
        release = self.ctrl.available_update()
        if release is None:
            return ("You have the newest version. " if at else "") + when
        if not release.has(self.P.update_kind):
            try:
                release.asset(self.P.update_kind)
            except updater.UpdateError as exc:
                return f"{exc} {when}"
        return f"Snip {release.version} is available. {when}"

    # ---- banner --------------------------------------------------------------
    def shown_release(self) -> updater.Release | None:
        """The release the banners offer (None: no banner)."""
        r = self.ctrl.available_update()
        if r is None or r.version == self.ctrl.settings["update_later"] or not r.has(self.P.update_kind):
            return None
        return r

    def build_banner(self, page, before) -> None:
        self.banner = UpdateBanner(page, self)
        self._before = before

    def refresh(self) -> None:
        r = self.shown_release()
        if r:
            self.banner.set(r.version, self.app._busy)
            if not self.banner.winfo_manager():
                self.banner.pack(pady=(0, 18), before=self._before)
        else:
            self.banner.pack_forget()
        if self.app.panel:
            self.app.panel.refresh()
        self._refresh_settings()

    def later(self) -> None:
        r = self.ctrl.available_update()
        if r:
            self.ctrl.settings["update_later"] = r.version
            self.ctrl.save_settings()
        self.refresh()

    def show_notes(self) -> None:
        r = self.ctrl.available_update()
        if r:
            self.app.show_window()
            NotesDialog(self.app, r, self.update_now)

    # ---- installing ------------------------------------------------------------
    def update_now(self) -> None:
        r = self.ctrl.available_update()
        if r is None or self.app._busy:
            return
        if self.app.panel:
            self.app.panel.close()
        self.app.show_window()  # the progress bar is there
        blocker = self.P.update_blocker()
        if blocker:
            if messagebox.askyesno("Update Snip", f"{blocker}\n\nOpen the release page?", parent=self.app):
                webbrowser.open(self.ctrl.updater.source.page(r.version))
            return
        if self.app.recorder:
            self.app.recorder.flush()  # the backup has the latest counts
        self.app.run_task(f"Updating to Snip {r.version}…", lambda p: self.ctrl.install_update(r, p),
                          on_success=lambda _: self.app.quit_app(force=True))

    # ---- Settings → Updates -----------------------------------------------------
    def build_settings(self, page) -> None:
        app, s = self.app, self.ctrl.settings
        from ui import small_button
        card = app._group(page, "Updates")
        self.check_btn = app._row(card, f"Snip {platform_base.APP_VERSION}", "",
                                  lambda m: PillButton(m, "Check for updates", self.check, width=104, height=36, size=13))
        self.check_desc = app._row_desc
        self.auto = app._row(card, "Check for updates automatically",
                             "Once a day, on Snip's page on GitHub. Nothing about you is sent.",
                             lambda m: W.Toggle(m, self._on_auto, s["check_updates"]))
        self.beta = app._row(card, "Beta updates", "Also offer test versions. They may have mistakes in them.",
                             lambda m: W.Toggle(m, self._on_beta, s["beta_updates"]))
        self.ext_btn = app._row(card, "Chrome extension", "", lambda m: small_button(m, "Install", self._extension))
        self.ext_desc = app._row_desc
        site = platform_base.WEBSITE_URL.split("//", 1)[-1].rstrip("/")
        app._row(card, "Website", f"{site}: downloads, help and what's new.",
                 lambda m: small_button(m, "Open", lambda: webbrowser.open(platform_base.WEBSITE_URL)))
        self._refresh_settings()

    def _refresh_settings(self) -> None:
        self.check_desc.configure(text=self.status_text())
        self.check_btn.configure(state="disabled" if self.checking or self.app._busy else "normal")
        info = self.ctrl.extension.info()
        ready = bool(info["installed"] and info["token"])
        if ready != getattr(self, "_ext_ready", None):
            self._ext_ready = ready
            self.ext_btn.set_text("Show folder" if ready else "Install")
        self.ext_desc.configure(text=(
            f"Version {info['version']} is in its permanent folder. In Chrome, open chrome://extensions, turn on "
            f"Developer mode, click “Load unpacked” and choose this folder: {info['path']}" if ready else
            "Puts the extension in a permanent folder, so it can be updated from Chrome with one click."))

    def _on_auto(self) -> None:
        self.ctrl.settings["check_updates"] = bool(self.auto.get())
        self.ctrl.save_settings()

    def _on_beta(self) -> None:
        self.ctrl.settings["beta_updates"] = bool(self.beta.get())
        self.ctrl.save_settings()
        self.check()

    def _extension(self) -> None:
        """Install the copy if needed, then show the folder and what to do."""
        ready = self._ext_ready
        try:
            info = self.ctrl.extension.install_bundled() if not ready else self.ctrl.extension.info()
        except (updater.UpdateError, OSError) as exc:
            log.exception("Installing the extension failed")
            messagebox.showerror("Chrome extension", str(exc), parent=self.app)
            return
        self._refresh_settings()
        if not ready:
            messagebox.showinfo(
                "The extension's folder is ready",
                "Now add it to Chrome:\n\n1. Open chrome://extensions.\n2. Turn on “Developer mode” (top right) and leave it on.\n"
                f"3. Click “Load unpacked” and choose this folder:\n\n{info['path']}\n\n"
                "If Snip is already in Chrome, do NOT remove it first: loading the new folder takes its "
                "place and keeps all your data.", parent=self.app)
        from pathlib import Path
        self.P.open_path(Path(info["path"]))
