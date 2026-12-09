"""Windows test setup. Every Windows API (ctypes.windll) and every command
(subprocess) is replaced by fakes, so these tests run on macOS and Linux too."""
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE.parent / "desktop-shared"))
sys.path.insert(0, str(HERE))

import platform_base  # noqa: E402
import platform_windows as pw  # noqa: E402

ORIGINAL = "127.0.0.1 localhost\r\n::1 localhost\r\n# my line\r\n"


class FakeKernel32:
    """File attributes kept in a dict; the read-only flag is really enforced
    with chmod so a forgotten 'clear' makes the test fail like on Windows."""

    def __init__(self):
        self.attrs: dict[str, int] = {}
        self.calls: list[tuple] = []
        self.last_error = 0
        self.mutexes: set[str] = set()

    def GetFileAttributesW(self, path):
        self.calls.append(("get", path))
        if not Path(path).exists():
            return pw.INVALID_FILE_ATTRIBUTES
        return self.attrs.get(path, 0x20)  # FILE_ATTRIBUTE_ARCHIVE

    def SetFileAttributesW(self, path, attrs):
        self.calls.append(("set", path, attrs))
        self.attrs[path] = attrs
        Path(path).chmod(0o444 if attrs & pw.FILE_ATTRIBUTE_READONLY else 0o644)
        return 1

    def CreateMutexW(self, _sec, _owner, name):
        self.last_error = pw.ERROR_ALREADY_EXISTS if name in self.mutexes else 0
        self.mutexes.add(name)
        return 1234

    def GetLastError(self):
        return self.last_error


class FakeShell32:
    def __init__(self):
        self.admin = True
        self.shellexecute: list[tuple] = []
        self.shellexecute_rc = 42

    def IsUserAnAdmin(self):
        return 1 if self.admin else 0

    def ShellExecuteW(self, hwnd, verb, exe, params, cwd, show):
        self.shellexecute.append((verb, exe, params, show))
        return self.shellexecute_rc

    def SetCurrentProcessExplicitAppUserModelID(self, _id):
        return 0


class Recorder:
    """Stands in for subprocess.run; returns canned results per command."""

    def __init__(self):
        self.calls: list[tuple[list, dict]] = []
        self.returncodes: dict[str, int] = {}

    def __call__(self, cmd, **kwargs):
        self.calls.append((list(cmd), kwargs))
        key = " ".join(cmd[:2])
        return subprocess.CompletedProcess(cmd, self.returncodes.get(key, 0), "", "")


@pytest.fixture
def fakes():
    k32, sh32 = FakeKernel32(), FakeShell32()
    user32 = SimpleNamespace(AllowSetForegroundWindow=lambda x: 1)
    gdi32 = SimpleNamespace(fonts=[])
    gdi32.AddFontResourceExW = lambda path, flags, res: gdi32.fonts.append((path, flags)) or 1
    shcore = SimpleNamespace(dpi=[])
    shcore.SetProcessDpiAwareness = lambda v: shcore.dpi.append(v) or 0
    windll = SimpleNamespace(kernel32=k32, shell32=sh32, user32=user32, gdi32=gdi32, shcore=shcore)
    return SimpleNamespace(windll=windll, k32=k32, shell32=sh32, gdi32=gdi32, shcore=shcore,
                           run=Recorder())


@pytest.fixture
def win(fakes, tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    monkeypatch.setenv("USERDOMAIN", "DESKTOP-PC")
    monkeypatch.setenv("USERNAME", "alex")
    monkeypatch.delenv("MYADBLOCKER_HOSTS", raising=False)
    p = platform_base.install(pw.WindowsPlatform(windll=fakes.windll, run=fakes.run))
    yield p
    platform_base._current = None


@pytest.fixture
def sandbox(win, tmp_path, monkeypatch):
    etc = tmp_path / "drivers" / "etc"
    etc.mkdir(parents=True)
    hosts = etc / "hosts"
    hosts.write_bytes(ORIGINAL.encode())
    monkeypatch.setenv("MYADBLOCKER_HOSTS", str(hosts))
    yield hosts
    hosts.chmod(0o644)
