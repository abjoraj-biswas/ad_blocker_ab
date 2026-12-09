"""Windows DNS filter + Chrome bridge (platform_windows.py), with faked
PowerShell, registry, Task Scheduler and health checks. Runs on any OS."""
import json
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

import dns_filter
import platform_base
import platform_windows as pw

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
GUID = "{11111111-2222-3333-4444-555555555555}"
ADAPTERS = [{"ifIndex": 12, "Name": "Wi-Fi", "InterfaceGuid": GUID},
            {"ifIndex": 7, "Name": "Ethernet", "InterfaceGuid": "{AAAA}"}]


class FakeReg:
    HKEY_LOCAL_MACHINE, HKEY_CURRENT_USER, REG_SZ = "HKLM", "HKCU", 1

    def __init__(self, values=None):
        self.values = values or {}   # (hive, path, name) -> value
        self.deleted = []

    class _Key:
        def __init__(self, reg, hive, path):
            self.reg, self.hive, self.path = reg, hive, path

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def OpenKey(self, hive, path):
        if not any(k[:2] == (hive, path) for k in self.values):
            raise OSError("no key")
        return self._Key(self, hive, path)

    def CreateKey(self, hive, path):
        return self._Key(self, hive, path)

    def QueryValueEx(self, key, name):
        try:
            return self.values[(key.hive, key.path, name)], 1
        except KeyError:
            raise OSError("no value")

    def SetValueEx(self, key, name, _r, _t, value):
        self.values[(key.hive, key.path, name)] = value

    def DeleteKey(self, hive, path):
        self.deleted.append(path)


@pytest.fixture
def dwin(fakes, tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    reg = FakeReg({("HKLM", rf"{pw.TCPIP_IF}\{GUID}", "NameServer"): "",
                   ("HKLM", rf"{pw.TCPIP_IF}\{GUID}", "DhcpNameServer"): "192.168.1.1 192.168.1.2",
                   ("HKLM", r"{}\{{AAAA}}".format(pw.TCPIP_IF), "NameServer"): "1.1.1.1,9.9.9.9"})
    ps = []

    def run(cmd, **kw):
        fakes.run.calls.append((list(cmd), kw))
        if cmd[0] == "powershell":
            ps.append(cmd[-1])
            out = json.dumps(ADAPTERS) if "Get-NetAdapter" in cmd[-1] else ""
            return subprocess.CompletedProcess(cmd, 0, out, "")
        key = " ".join(cmd[:2])
        return subprocess.CompletedProcess(cmd, fakes.run.returncodes.get(key, 0), "", "")

    p = platform_base.install(pw.WindowsPlatform(windll=fakes.windll, run=run, registry=reg,
                                                 sleep=lambda s: None))
    p.ps, p.reg = ps, reg
    yield p
    platform_base._current = None


def test_dns_task_runs_as_system_at_boot_and_restarts():
    xml = pw.dns_task_xml([r"C:\Program Files\Snip\Snip.exe", "--dns-service",
                           "--data-dir", r"C:\Users\a b\AppData\Roaming\Snip"])
    root = ET.fromstring(xml.split("?>", 1)[1])
    assert root.find("t:Principals/t:Principal/t:UserId", NS).text == "S-1-5-18"
    assert root.find("t:Triggers/t:BootTrigger", NS) is not None
    assert root.find("t:Settings/t:RestartOnFailure/t:Count", NS).text == "999"
    assert root.find("t:Settings/t:ExecutionTimeLimit", NS).text == "PT0S"
    assert '"C:\\Users\\a b\\AppData\\Roaming\\Snip"' in root.find("t:Actions/t:Exec/t:Arguments", NS).text


def test_service_gets_the_users_folders(dwin, tmp_path):
    cmd = dwin.service_command()
    assert cmd[cmd.index("--data-dir") + 1] == str(tmp_path / "Roaming" / "Snip")
    assert cmd[cmd.index("--log-dir") + 1] == str(tmp_path / "Local" / "Snip" / "logs")


def test_enable_order_and_saved_originals(dwin, fakes, monkeypatch):
    monkeypatch.setattr(dns_filter, "health_check", lambda **k: True)
    dwin.enable_dns_filter()
    cmds = [c for c, _ in fakes.run.calls]
    create = next(i for i, c in enumerate(cmds) if c[:2] == ["schtasks", "/Create"])
    runi = next(i for i, c in enumerate(cmds) if c[:2] == ["schtasks", "/Run"])
    setdns = next(i for i, c in enumerate(cmds) if c[0] == "powershell" and "Set-DnsClient" in c[-1])
    assert create < runi < setdns  # DNS only changes once the filter runs
    assert "@(12,7)" in cmds[setdns][-1] and "'127.0.0.1','::1'" in cmds[setdns][-1]
    saved = {a["name"]: a for a in json.loads(dwin.dns_original_path().read_text())["adapters"]}
    assert saved["Wi-Fi"]["v4"] == [] and saved["Ethernet"]["v4"] == ["1.1.1.1", "9.9.9.9"]
    assert all(kw.get("creationflags") == pw.CREATE_NO_WINDOW for _, kw in fakes.run.calls)


def test_enable_failure_leaves_dns_untouched(dwin, fakes, monkeypatch):
    monkeypatch.setattr(dns_filter, "health_check", lambda **k: False)
    with pytest.raises(platform_base.DnsFilterError, match="port 53"):
        dwin.enable_dns_filter()
    cmds = [c for c, _ in fakes.run.calls]
    assert not any(c[0] == "powershell" and "Set-DnsClient" in c[-1] for c in cmds)
    assert ["schtasks", "/Delete", "/TN", pw.DNS_TASK_NAME, "/F"] in cmds


def test_disable_restores_dhcp_and_static(dwin, fakes, monkeypatch):
    monkeypatch.setattr(dns_filter, "health_check", lambda **k: True)
    dwin.enable_dns_filter()
    dwin.ps.clear()
    dwin.disable_dns_filter()
    script = dwin.ps[-1]
    assert "-InterfaceIndex 12 -ResetServerAddresses" in script             # Wi-Fi was DHCP
    assert "-InterfaceIndex 7 -ServerAddresses @('1.1.1.1','9.9.9.9')" in script  # Ethernet was static
    cmds = [c for c, _ in fakes.run.calls]
    restore = max(i for i, c in enumerate(cmds) if c[0] == "powershell")
    delete = max(i for i, c in enumerate(cmds) if c[:2] == ["schtasks", "/Delete"])
    assert restore < delete  # DNS back first, then the filter goes
    assert not dwin.dns_original_path().exists()


def test_upstream_static_first_then_dhcp(dwin):
    dwin.dns_original_path().write_text(json.dumps({"adapters": [
        {"index": 12, "guid": GUID, "v4": [], "v6": []}]}))
    assert dwin.upstream_dns() == ["192.168.1.1", "192.168.1.2"]
    dwin.dns_original_path().write_text(json.dumps({"adapters": [
        {"index": 7, "guid": "{AAAA}", "v4": ["1.1.1.1"], "v6": []}]}))
    assert dwin.upstream_dns() == ["1.1.1.1"]


def test_native_host_registered_in_hkcu_for_each_browser(dwin, monkeypatch, tmp_path):
    import sys
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Program Files\Snip\Snip.exe")
    written = dwin.register_native_host()
    m = json.loads(written[0].read_text())
    assert m["path"].endswith("SnipHost.exe")  # not the admin exe: no UAC prompt for Chrome
    keys = [k for k in dwin.reg.values if k[0] == "HKCU"]
    assert len(keys) == 4 and all(v == str(written[0]) for k, v in dwin.reg.values.items() if k[0] == "HKCU")
    assert any("Google\\Chrome\\NativeMessagingHosts\\com.snip.stats" in k[1] for k in keys)
    dwin.unregister_native_host()
    assert len(dwin.reg.deleted) == 4


def test_source_native_host_bat_uses_crlf(dwin, monkeypatch):
    import sys
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    bat = Path(dwin.native_host_path())
    raw = bat.read_bytes()
    assert raw.startswith(b"@echo off\r\n") and b"\r\r\n" not in raw and b"--native-host %*" in raw


def test_windows_main_skips_uac_for_chrome_and_service():
    import app_main
    assert app_main.runs_without_window(["SnipHost.exe", "chrome-extension://x/", "--parent-window=0"])
    assert app_main.runs_without_window(["Snip.exe", "--dns-service", "--data-dir", "x"])
    assert not app_main.runs_without_window(["Snip.exe"])


ROOT = Path(__file__).resolve().parents[1]


def test_uninstaller_keeps_statistics_and_removes_dns_task():
    iss = (ROOT / "installer" / "Snip.iss").read_text()
    delete = iss.split("[UninstallDelete]", 1)[1].split("\n[", 1)[0]  # just that section
    rules = [l for l in delete.splitlines() if l.strip() and not l.lstrip().startswith(";")]
    assert rules == ['Type: filesandordirs; Name: "{app}"']  # never %APPDATA%\Snip
    assert '"/Delete /TN ""{#AppName} DNS"" /F"' in iss and '#define AppName "Snip"' in iss


def test_spec_builds_a_non_admin_chrome_host():
    spec = (ROOT / "Snip.spec").read_text()
    host = spec.split("host = EXE(", 1)[1].split(")\n", 1)[0]
    assert "name='SnipHost'" in host and "uac_admin=False" in host and "console=True" in host
    assert "host," in spec.split("COLLECT(", 1)[1]
