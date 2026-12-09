"""Tests for platform_windows.py, runnable on any OS (Windows APIs are faked).

Covered: paths, hosts writing with the read-only attribute, ipconfig
/flushdns, the Task Scheduler task, elevation (UAC relaunch), the single
instance mutex, fonts, DPI and the friendly Defender message."""
import sys
import xml.etree.ElementTree as ET
from pathlib import Path, PureWindowsPath

import pytest

import hosts_manager as hm
import platform_base
import platform_windows as pw
import theme
from conftest import ORIGINAL

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

def test_paths(win, tmp_path):
    assert PureWindowsPath(win.hosts_path()) == PureWindowsPath(r"C:\Windows\System32\drivers\etc\hosts")
    assert win.backup_path().name == "hosts.snip.bak"
    assert win.data_dir() == tmp_path / "Roaming" / "Snip"
    assert (win.data_dir() / "settings.json").parent.exists()
    assert win.log_dir() == tmp_path / "Local" / "Snip" / "logs"
    assert win.device_name == "this PC" and win.tray_place == "system tray"
    assert win.fallback_font == "Segoe UI" and win.fallback_display_font == "Segoe UI Semibold"


def test_hosts_path_falls_back_without_systemroot(win, monkeypatch):
    monkeypatch.delenv("SystemRoot", raising=False)
    monkeypatch.delenv("WINDIR", raising=False)
    assert str(win.hosts_path()).startswith("C:\\Windows")


def test_resources_found_in_windows_and_shared_folders(win):
    assert win.resource_path("assets/tray.png").exists()
    assert win.resource_path("icon.ico").exists()
    assert win.resource_path("assets/fonts/" + theme.FONT_FILES["body"][400]).exists()


# ---------------------------------------------------------------------------
# Writing the hosts file
# ---------------------------------------------------------------------------

def test_write_backup_flush_and_crlf(win, sandbox, fakes):
    new, _ = hm.compute_new_hosts(win.read_hosts(), ["ads.example.com"], [], True)
    win.write_hosts(new)
    assert sandbox.read_bytes() == new.encode()
    assert b"\r\n0.0.0.0 ads.example.com\r\n" in sandbox.read_bytes()  # keeps CRLF
    assert win.backup_path().read_bytes() == ORIGINAL.encode()
    cmd, kwargs = fakes.run.calls[-1]
    assert cmd == ["ipconfig", "/flushdns"]
    assert kwargs["creationflags"] == pw.CREATE_NO_WINDOW == 0x08000000


def test_readonly_attribute_cleared_then_restored(win, sandbox, fakes):
    path = str(sandbox)
    fakes.k32.SetFileAttributesW(path, pw.FILE_ATTRIBUTE_READONLY | 0x20)
    fakes.k32.calls.clear()

    win.write_hosts(ORIGINAL + "0.0.0.0 ads.com\r\n")

    assert sandbox.read_text(newline="").endswith("0.0.0.0 ads.com\r\n")
    sets = [c for c in fakes.k32.calls if c[0] == "set"]
    assert sets == [("set", path, 0x20), ("set", path, pw.FILE_ATTRIBUTE_READONLY | 0x20)]
    assert fakes.k32.attrs[path] & pw.FILE_ATTRIBUTE_READONLY


def test_readonly_restored_even_when_write_fails(win, sandbox, fakes, monkeypatch):
    path = str(sandbox)
    fakes.k32.SetFileAttributesW(path, pw.FILE_ATTRIBUTE_READONLY)
    monkeypatch.setattr(win, "replace_with_retry",
                        lambda *a, **k: (_ for _ in ()).throw(PermissionError("locked")))
    with pytest.raises(PermissionError):
        win.write_hosts(ORIGINAL + "0.0.0.0 ads.com\r\n")
    assert sandbox.read_bytes() == ORIGINAL.encode()
    assert fakes.k32.attrs[path] == pw.FILE_ATTRIBUTE_READONLY


def test_normal_file_attributes_untouched(win, sandbox, fakes):
    win.write_hosts(ORIGINAL + "# x\r\n")
    assert not [c for c in fakes.k32.calls if c[0] == "set"]


def test_flushdns_failure_is_not_fatal(win, sandbox, fakes):
    def boom(cmd, **kw):
        raise OSError("ipconfig missing")
    win.run = boom
    win.write_hosts(ORIGINAL + "# y\r\n")  # no exception
    assert sandbox.read_text(newline="").endswith("# y\r\n")


# ---------------------------------------------------------------------------
# Start with Windows (Task Scheduler)
# ---------------------------------------------------------------------------

def test_autostart_creates_task_from_xml(win, fakes, monkeypatch):
    seen = {}
    real = fakes.run

    def capture(cmd, **kw):
        if cmd[:2] == ["schtasks", "/Create"]:
            xml_path = cmd[cmd.index("/XML") + 1]
            seen["xml"] = Path(xml_path).read_bytes().decode("utf-16")
        return real(cmd, **kw)

    win.run = capture
    win.set_autostart(True)

    cmd, kwargs = fakes.run.calls[-1]
    assert cmd[:4] == ["schtasks", "/Create", "/TN", "Snip"]
    assert cmd[-1] == "/F" and "/XML" in cmd
    assert kwargs["creationflags"] == pw.CREATE_NO_WINDOW
    assert not Path(cmd[cmd.index("/XML") + 1]).exists()  # temp XML removed

    root = ET.fromstring(seen["xml"].split("?>", 1)[1])
    assert root.find("t:Principals/t:Principal/t:RunLevel", NS).text == "HighestAvailable"
    assert root.find("t:Triggers/t:LogonTrigger/t:UserId", NS).text == "DESKTOP-PC\\alex"
    assert root.find("t:Settings/t:ExecutionTimeLimit", NS).text == "PT0S"
    assert root.find("t:Settings/t:DisallowStartIfOnBatteries", NS).text == "false"
    assert root.find("t:Actions/t:Exec/t:Arguments", NS).text.endswith("--background")


def test_autostart_frozen_runs_exe(win, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Program Files\Snip\Snip.exe")
    assert win.launch_command() == [r"C:\Program Files\Snip\Snip.exe", "--background"]
    xml = pw.task_xml(win.launch_command(), "PC\\a&b")
    root = ET.fromstring(xml.split("?>", 1)[1])
    assert root.find("t:Actions/t:Exec/t:Command", NS).text == r"C:\Program Files\Snip\Snip.exe"
    assert root.find("t:Actions/t:Exec/t:Arguments", NS).text == "--background"
    assert root.find("t:Principals/t:Principal/t:UserId", NS).text == "PC\\a&b"  # escaped OK


def test_autostart_source_paths_with_spaces_are_quoted(win):
    xml = pw.task_xml([r"C:\Py 3\pythonw.exe", r"C:\My Apps\main.py", "--background"], "u")
    root = ET.fromstring(xml.split("?>", 1)[1])
    assert root.find("t:Actions/t:Exec/t:Arguments", NS).text == '"C:\\My Apps\\main.py" --background'


def test_autostart_removed_and_queried(win, fakes):
    win.set_autostart(False)
    assert fakes.run.calls[-1][0] == ["schtasks", "/Delete", "/TN", "Snip", "/F"]
    assert win.autostart_enabled()  # fake schtasks /Query returns 0
    fakes.run.returncodes["schtasks /Query"] = 1
    assert not win.autostart_enabled()


def test_autostart_failure_raises(win, fakes):
    fakes.run.returncodes["schtasks /Create"] = 1
    with pytest.raises(RuntimeError, match="Task Scheduler"):
        win.set_autostart(True)


# ---------------------------------------------------------------------------
# Elevation
# ---------------------------------------------------------------------------

def test_admin_continues(win, fakes):
    assert win.ensure_admin(["main.py"]) == "ok"
    assert fakes.shell32.shellexecute == []


def test_non_admin_relaunches_with_runas(win, fakes, monkeypatch):
    fakes.shell32.admin = False
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    assert win.ensure_admin(["C:\\app dir\\main.py", "--background"]) == "relaunched"
    verb, exe, params, show = fakes.shell32.shellexecute[0]
    assert verb == "runas"
    assert exe == win._python_for_gui()
    assert params.endswith("main.py\" --background") or params.endswith("main.py --background")
    assert "--background" in params


def test_frozen_relaunch_uses_exe(win, fakes, monkeypatch):
    fakes.shell32.admin = False
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Apps\Snip.exe")
    win.ensure_admin([r"C:\Apps\Snip.exe", "--status"])
    assert fakes.shell32.shellexecute[0][1:3] == (r"C:\Apps\Snip.exe", "--status")


def test_uac_declined(win, fakes):
    fakes.shell32.admin = False
    fakes.shell32.shellexecute_rc = 5  # SE_ERR_ACCESSDENIED: user clicked No
    assert win.ensure_admin(["main.py"]) == "declined"


def test_test_hosts_override_needs_no_admin(win, fakes, sandbox):
    fakes.shell32.admin = False
    assert win.ensure_admin(["main.py"]) == "ok"


# ---------------------------------------------------------------------------
# Single instance, fonts, DPI
# ---------------------------------------------------------------------------

def test_single_instance_mutex(fakes):
    first = pw.WindowsPlatform(windll=fakes.windll, run=fakes.run)
    second = pw.WindowsPlatform(windll=fakes.windll, run=fakes.run)
    assert first.acquire_instance_lock()
    assert not second.acquire_instance_lock()


def test_font_registered_privately(win, fakes):
    assert win.register_font(r"C:\x\font.ttf")
    assert fakes.gdi32.fonts == [(r"C:\x\font.ttf", pw.FR_PRIVATE)]
    assert pw.FR_PRIVATE == 0x10


def test_fonts_load_falls_back_to_segoe(win, fakes):
    import fonts
    fakes.gdi32.AddFontResourceExW = lambda *a: 0
    fonts.load()
    assert fonts.face("display", 600) == ("Segoe UI Semibold", "normal")
    assert fonts.face("body", 400) == ("Segoe UI", "normal")
    assert fonts.face("body", 700) == ("Segoe UI", "bold")
    # One role can fall back without the other.
    fakes.gdi32.AddFontResourceExW = lambda path, *a: int(theme.FONT_BODY in path)
    fonts.load()
    assert fonts.face("display", 600)[0] == "Segoe UI Semibold"
    assert fonts.face("body", 500) == (f"{theme.FONT_BODY} Medium", "normal")
    fakes.gdi32.AddFontResourceExW = lambda *a: 1
    fonts.load()
    assert fonts.face("display", 600) == (f"{theme.FONT_DISPLAY} SemiBold", "normal")
    assert fonts.face("display", 700) == (theme.FONT_DISPLAY, "bold")


def test_dpi_awareness(win, fakes):
    win.prepare_process()
    assert fakes.shcore.dpi == [pw.PROCESS_PER_MONITOR_DPI_AWARE]


def test_dark_title_bar(win):
    calls = []

    class Dwm:
        def DwmSetWindowAttribute(self, hwnd, attr, ptr, size):
            calls.append((hwnd, attr, size))
            return 0

    win.windll.dwmapi = Dwm()
    win.windll.user32.GetParent = lambda h: 777

    class App:
        def winfo_id(self):
            return 5

    win.on_appearance_changed(App(), True)
    assert calls == [(777, pw.DWMWA_USE_IMMERSIVE_DARK_MODE, 4)]


# ---------------------------------------------------------------------------
# Friendly errors
# ---------------------------------------------------------------------------

def test_defender_message_when_admin_but_blocked(win):
    title, msg = win.friendly_error(PermissionError(13, "Access is denied"))
    assert title == "Windows blocked the change"
    assert "Windows Security" in msg and "Protection history" in msg and "exclusion" in msg
    assert str(win.hosts_path()) in msg


def test_verify_error_also_points_to_defender(win):
    title, _ = win.friendly_error(platform_base.HostsVerifyError("reverted"))
    assert title == "Windows blocked the change"


def test_not_admin_message(win, fakes):
    fakes.shell32.admin = False
    title, msg = win.friendly_error(PermissionError("denied"))
    assert title == "Administrator rights needed"


def test_ui_mapping_uses_platform_and_log_hint(win):
    from ui import friendly_error
    title, msg = friendly_error(PermissionError("denied"))
    assert title == "Windows blocked the change"
    assert str(win.log_file()) in msg
    title, msg = friendly_error(platform_base.PrivilegeCancelled())
    assert "administrator prompt" in msg


def test_no_internet_message(win):
    import urllib.error
    from ui import friendly_error
    title, _ = friendly_error(urllib.error.URLError("getaddrinfo failed"))
    assert "internet" in title.lower()


def test_texts_say_pc_not_mac(win):
    for text in (win.device_name, win.autostart_title, win.autostart_description,
                 win.update_hint, win.cancelled_message):
        assert "Mac" not in text and "password" not in text.lower()


# ---------------------------------------------------------------------------
# Quick panel
# ---------------------------------------------------------------------------

def test_quick_panel_opens_above_the_taskbar():
    import types

    def work_area(action, _n, area, _flags):
        assert action == pw.SPI_GETWORKAREA
        area._obj[:] = [0, 0, 1920, 1032]
        return 1
    p = pw.WindowsPlatform(windll=types.SimpleNamespace(
        user32=types.SimpleNamespace(SystemParametersInfoW=work_area)))
    app = types.SimpleNamespace(winfo_screenwidth=lambda: 1920, winfo_screenheight=lambda: 1080)
    assert p.panel_position(app, 320, 431) == (1920 - 320 - 12, 1032 - 431 - 12)
    broken = pw.WindowsPlatform(windll=types.SimpleNamespace())
    assert broken.panel_position(app, 320, 431) == (1588, 1080 - 48 - 431 - 12)
