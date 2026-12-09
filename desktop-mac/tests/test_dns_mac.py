"""macOS DNS filter + Chrome bridge (platform_mac.py). No password prompt is
shown and no real DNS setting changes: networksetup/osascript are faked."""
import json
import os
import plistlib
import shlex
import subprocess
import sys

import pytest

import platform_base
import platform_mac as pm

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")

ORDER = """An asterisk (*) denotes that a network service is disabled.
(1) Wi-Fi
(Hardware Port: Wi-Fi, Device: en0)

(2) USB 10/100/1000 LAN
(Hardware Port: USB 10/100/1000 LAN, Device: en7)

(3) Urban VPN Desktop
(Hardware Port: com.urban.vpn, Device: )

(*) Old Ethernet
(Hardware Port: Ethernet, Device: en5)
"""


def test_parse_service_order_skips_vpns_and_disabled():
    assert pm.parse_service_order(ORDER) == [("Wi-Fi", "en0"), ("USB 10/100/1000 LAN", "en7")]


def test_parse_dns_servers_and_dhcp():
    assert pm.parse_dns_servers("There aren't any DNS Servers set on Wi-Fi.\n") == []
    assert pm.parse_dns_servers("1.1.1.1\n2606:4700:4700::1111\n") == ["1.1.1.1", "2606:4700:4700::1111"]
    packet = "op = BOOTREPLY\ndomain_name_server (ip_mult): {192.168.1.1, 8.8.8.8}\nend\n"
    assert pm.parse_dhcp_dns(packet) == ["192.168.1.1", "8.8.8.8"]
    assert pm.parse_dhcp_dns("nothing") == []


def test_enable_script_waits_for_filter_before_touching_dns():
    script = pm.build_dns_enable_script("/tmp/p.plist", ["Wi-Fi", "USB LAN"], None)
    wait = script.index("health.snip.internal")
    first_dns = script.index("networksetup -setdnsservers")
    assert script.index("launchctl bootstrap") < wait < first_dns
    assert "networksetup -setdnsservers Wi-Fi 127.0.0.1 ::1" in script
    assert "networksetup -setdnsservers 'USB LAN' 127.0.0.1 ::1" in script
    # if the filter never answers, the daemon is removed and the script exits before any DNS change
    bail = script.index(pm.DNS_NOT_STARTED)
    assert bail < first_dns and "exit 3" in script[bail:first_dns]


def test_enable_script_is_valid_shell():
    script = pm.build_dns_enable_script("/tmp/x y.plist", ["Wi-Fi", "Bob's LAN"], "true")
    assert subprocess.run(["/bin/sh", "-n", "-c", script]).returncode == 0
    script = pm.build_dns_disable_script({"Wi-Fi": [], "Bob's LAN": ["1.1.1.1", "9.9.9.9"]}, None)
    assert subprocess.run(["/bin/sh", "-n", "-c", script]).returncode == 0


def test_disable_script_restores_dns_before_stopping_filter():
    script = pm.build_dns_disable_script({"Wi-Fi": [], "LAN": ["1.1.1.1"]}, None)
    assert "networksetup -setdnsservers Wi-Fi Empty" in script
    assert "networksetup -setdnsservers LAN 1.1.1.1" in script
    assert script.index("setdnsservers") < script.index("launchctl bootout")
    assert "set -e" not in script  # best effort: every step runs


@pytest.fixture
def mac(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    p = platform_base.install(pm.MacPlatform())
    outputs = {("networksetup", "-listnetworkserviceorder"): ORDER,
               ("networksetup", "-getdnsservers", "Wi-Fi"): "There aren't any DNS Servers set on Wi-Fi.",
               ("networksetup", "-getdnsservers", "USB 10/100/1000 LAN"): "1.1.1.1\n127.0.0.1\n",
               ("route", "-n", "get", "default"): "   route to: default\n  interface: en0\n",
               ("ipconfig", "getpacket", "en0"): "domain_name_server (ip_mult): {10.0.0.1}\n"}
    monkeypatch.setattr(p, "_out", lambda *cmd: outputs.get(cmd, ""))
    yield p
    platform_base._current = None


def test_daemon_plist(mac):
    d = mac.dns_daemon_plist()
    args = d["ProgramArguments"]
    assert "--dns-service" in args and args[-2:] == ["--run-as", f"{os.getuid()}:{os.getgid()}"]
    assert d["KeepAlive"] is True and d["RunAtLoad"] is True
    assert d["EnvironmentVariables"]["SNIP_DATA_DIR"] == str(mac.data_dir())
    plistlib.dumps(d)  # serialisable


def test_enable_saves_originals_and_runs_one_root_script(mac, monkeypatch, tmp_path):
    scripts = []
    monkeypatch.setattr(pm, "run_as_admin", scripts.append)
    mac.enable_dns_filter()
    assert len(scripts) == 1  # one password prompt
    saved = json.loads(mac.dns_original_path().read_text())["services"]
    assert saved == {"Wi-Fi": [], "USB 10/100/1000 LAN": ["1.1.1.1"]}  # never our own 127.0.0.1
    # a second enable must not overwrite the real originals with 127.0.0.1
    mac._out = lambda *cmd: "127.0.0.1\n::1\n" if "-getdnsservers" in cmd else ORDER
    mac.enable_dns_filter()
    assert json.loads(mac.dns_original_path().read_text())["services"] == saved


def test_enable_failure_is_explained(mac, monkeypatch):
    def fail(script):
        raise platform_base.HostsWriteError(pm.DNS_NOT_STARTED)
    monkeypatch.setattr(pm, "run_as_admin", fail)
    with pytest.raises(platform_base.DnsFilterError, match="left unchanged"):
        mac.enable_dns_filter()


def test_disable_restores_saved_settings(mac, monkeypatch):
    mac.dns_original_path().write_text(json.dumps({"services": {"Wi-Fi": [], "LAN": ["9.9.9.9"]}}))
    scripts = []
    monkeypatch.setattr(pm, "run_as_admin", scripts.append)
    mac.disable_dns_filter()
    assert "setdnsservers Wi-Fi Empty" in scripts[0] and "setdnsservers LAN 9.9.9.9" in scripts[0]
    assert not mac.dns_original_path().exists()


def test_upstream_prefers_manual_then_dhcp(mac):
    assert mac.upstream_dns() == ["10.0.0.1"]  # Wi-Fi had no manual DNS: use DHCP
    mac.dns_original_path().write_text(json.dumps({"services": {"Wi-Fi": ["1.1.1.1"]}}))
    assert mac.upstream_dns() == ["1.1.1.1"]


def test_native_host_registered_for_installed_browsers(mac):
    support = mac.data_dir().parent  # ~/Library/Application Support
    (support / "Google" / "Chrome").mkdir(parents=True)
    written = mac.register_native_host()
    assert [w.parent.parent.name for w in written] == ["Chrome"]
    m = json.loads(written[0].read_text())
    assert m["allowed_origins"] == ["chrome-extension://jejkcfepcpnlbioppnkpbcbdplpndlef/"]
    assert os.access(m["path"], os.X_OK)


def test_native_host_end_to_end_from_source(mac, tmp_path):
    """Run the real wrapper the way Chrome does and send one batch."""
    import struct
    support = mac.data_dir().parent
    (support / "Google" / "Chrome").mkdir(parents=True)
    m = json.loads(mac.register_native_host()[0].read_text())
    msg = json.dumps({"type": "counts", "batch_id": "e2e-batch-0001", "hour": "2026-12-09 10",
                      "domains": {"ads.example.com": 4}}).encode()
    r = subprocess.run([m["path"], "chrome-extension://jejkcfepcpnlbioppnkpbcbdplpndlef/"],
                       input=struct.pack("=I", len(msg)) + msg, capture_output=True, timeout=60,
                       env={**os.environ, "HOME": os.environ["HOME"]})
    n = struct.unpack("=I", r.stdout[:4])[0]
    assert json.loads(r.stdout[4:4 + n]) == {"ok": True, "recorded": True}, r.stderr
    import stats
    db = stats.open_db(mac.data_dir())
    assert db.lifetime()["chrome_blocked"] == 4
    db.close()
