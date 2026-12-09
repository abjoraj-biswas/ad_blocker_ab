"""Controller + statistics + DNS-filter method, with a fake platform."""
import pytest

import blocklists
import hosts_manager as hm
import platform_base
from conftest import ORIGINAL, TempPlatform


class FakeDnsPlatform(TempPlatform):
    supports_dns_filter = True

    def __init__(self, base):
        super().__init__(base)
        self.installed = False
        self.calls = []
        self.fail = None

    def dns_filter_installed(self):
        return self.installed

    def enable_dns_filter(self, hosts_text=None):
        self.calls.append(("enable", hosts_text))
        if self.fail:
            raise self.fail
        if hosts_text is not None:
            self.write_hosts(hosts_text)
        self.installed = True

    def disable_dns_filter(self, hosts_text=None):
        self.calls.append(("disable", hosts_text))
        if hosts_text is not None:
            self.write_hosts(hosts_text)
        self.installed = False


@pytest.fixture
def fplat(tmp_path, monkeypatch):
    p = platform_base.install(FakeDnsPlatform(tmp_path / "config"))
    hosts = tmp_path / "hosts"
    hosts.write_text(ORIGINAL)
    monkeypatch.setenv("SNIP_HOSTS", str(hosts))
    p.hosts = hosts
    yield p
    platform_base._current = None


def test_switch_to_dns_removes_hosts_section_in_the_same_step(fplat, monkeypatch):
    from controller import Controller
    import dns_filter
    blocklists.save_cache(["ads.example.com"])
    ctrl = Controller()
    ctrl.apply(True)
    assert "ads.example.com" in fplat.hosts.read_text()

    ctrl.set_blocking_method("dns")
    assert fplat.calls[-1][0] == "enable"
    assert fplat.hosts.read_text() == ORIGINAL  # section gone, so lookups reach the filter
    assert ctrl.method == "dns" and ctrl.settings["protection_enabled"]

    # Protection on/off is now just a setting: no hosts write, no prompt.
    writes = []
    monkeypatch.setattr(fplat, "write_hosts", lambda t: writes.append(t))
    ctrl.apply(False)
    ctrl.apply(True)
    assert writes == []
    monkeypatch.setattr(dns_filter, "health_check", lambda **k: True)
    st = ctrl.status()
    assert st["method"] == "dns" and st["protected"] and st["blocked_count"] == 1
    monkeypatch.setattr(dns_filter, "health_check", lambda **k: False)
    st = ctrl.status()
    assert not st["protected"] and "isn't answering" in st["error"]


def test_switch_back_restores_hosts_section(fplat):
    from controller import Controller
    blocklists.save_cache(["ads.example.com"])
    ctrl = Controller()
    ctrl.settings["protection_enabled"] = True
    ctrl.set_blocking_method("dns")
    ctrl.set_blocking_method("hosts")
    action, hosts_text = fplat.calls[-1]
    assert action == "disable"
    assert hm.section_domains(fplat.hosts.read_text()) == ["ads.example.com"]
    assert ctrl.method == "hosts" and not fplat.installed


def test_failed_switch_changes_nothing(fplat):
    from controller import Controller
    ctrl = Controller()
    fplat.fail = platform_base.DnsFilterError("didn't start")
    with pytest.raises(platform_base.DnsFilterError):
        ctrl.set_blocking_method("dns")
    assert ctrl.method == "hosts"
    import settings as settings_mod
    assert settings_mod.load()["blocking_method"] == "hosts"


def test_uninstall_removes_dns_filter_but_keeps_statistics(fplat):
    from controller import Controller
    ctrl = Controller()
    ctrl.set_blocking_method("dns")
    ctrl.stats.record(dns={"a.com": 5})
    done = ctrl.uninstall_cleanup()
    assert any("DNS filter" in d for d in done)
    assert not fplat.installed
    ctrl.close()
    import stats
    db = stats.open_db(fplat.data_dir())
    assert db.lifetime()["total_blocked"] == 5  # stats.db survives an uninstall
    db.close()


def test_blocklist_update_is_counted(fplat, monkeypatch):
    from controller import Controller
    monkeypatch.setattr(blocklists, "download", lambda url, progress=None: "0.0.0.0 a.com\n")
    ctrl = Controller()
    ctrl.update_blocklists(apply_after=False)
    assert ctrl.stats.lifetime()["blocklist_updates"] == 1
    ctrl.close()


def test_formatting_helpers():
    import stats_ui as U
    assert U.format_since("2026-12-09T10:00:00") == "since 9 Dec 2026"
    assert U.format_duration(59 * 60) == "59 min"
    assert U.format_duration(3 * 3600 + 1800) == "3.5 h"
    assert U.format_duration(1_204 * 3600) == "1,204 h"
    assert [U.compact(n) for n in (950, 1200, 34_000, 1_500_000)] == ["950", "1.2k", "34k", "1.5M"]
