"""Unit tests for the hosts-file section writer (hosts_manager.py)."""
import pytest

import hosts_manager as hm
from hosts_manager import MARK_END, MARK_START, HostsFormatError

# A typical macOS /etc/hosts with a user's own custom entries.
USER_HOSTS = (
    "##\n"
    "# Host Database\n"
    "#\n"
    "# localhost is used to configure the loopback interface\n"
    "##\n"
    "127.0.0.1\tlocalhost\n"
    "255.255.255.255\tbroadcasthost\n"
    "::1             localhost\n"
    "\n"
    "# my dev servers\n"
    "192.168.1.20   nas.home\n"
    "10.0.0.5 printer.local   # office printer\n"
)


def user_lines(text):
    """All lines outside our markers."""
    lines = hm.split_lines(text)
    found = hm.find_section(lines)
    if found is None:
        return lines
    s, e = found
    return lines[:s] + lines[e + 1:]


# ---------------------------------------------------------------------------
# Keeping the user's lines
# ---------------------------------------------------------------------------

def test_missing_section_is_appended_and_user_lines_kept():
    new, count = hm.compute_new_hosts(USER_HOSTS, ["ads.example.com"], [], enabled=True)
    assert count == 1
    assert new.startswith(USER_HOSTS)  # everything before is byte-identical
    assert f"{MARK_START}\n" in new
    assert "0.0.0.0 ads.example.com\n" in new
    assert new.endswith(f"{MARK_END}\n")


def test_existing_section_is_replaced_only():
    first, _ = hm.compute_new_hosts(USER_HOSTS, ["old.example.com"], [], enabled=True)
    # User adds their own line AFTER our section; it must survive too.
    first += "172.16.0.9 after-section.lan\n"
    second, count = hm.compute_new_hosts(first, ["new.example.com", "two.example.com"], [], True)
    assert count == 2
    assert "old.example.com" not in second
    assert "0.0.0.0 new.example.com" in second
    assert "".join(user_lines(second)) == USER_HOSTS + "172.16.0.9 after-section.lan\n"
    assert second.count(MARK_START) == 1 and second.count(MARK_END) == 1


def test_section_in_middle_keeps_position():
    section, _ = hm.build_section(["x.com"])
    text = "127.0.0.1 localhost\n" + section + "10.0.0.1 router.lan\n"
    new, _ = hm.compute_new_hosts(text, ["y.com"], [], True)
    lines = new.splitlines()
    assert lines[0] == "127.0.0.1 localhost"
    assert lines[-1] == "10.0.0.1 router.lan"
    assert "0.0.0.0 y.com" in lines and "0.0.0.0 x.com" not in lines


def test_disable_removes_section_and_restores_original_exactly():
    on, _ = hm.compute_new_hosts(USER_HOSTS, ["a.com", "b.com"], [], enabled=True)
    off, count = hm.compute_new_hosts(on, ["a.com"], [], enabled=False)
    assert count == 0
    assert off == USER_HOSTS


def test_disable_without_section_is_noop():
    off, count = hm.compute_new_hosts(USER_HOSTS, ["a.com"], [], enabled=False)
    assert off == USER_HOSTS and count == 0


def test_file_without_trailing_newline():
    text = "127.0.0.1 localhost"  # no final newline
    new, _ = hm.compute_new_hosts(text, ["ads.com"], [], True)
    assert new.startswith("127.0.0.1 localhost\n" + MARK_START)


def test_empty_file():
    new, count = hm.compute_new_hosts("", ["ads.com"], [], True)
    assert new.startswith(MARK_START) and count == 1


def test_crlf_line_endings_preserved():
    text = USER_HOSTS.replace("\n", "\r\n")
    new, _ = hm.compute_new_hosts(text, ["ads.com"], [], True)
    assert new.startswith(text)
    # our section uses the file's CRLF style too
    assert f"{MARK_START}\r\n" in new and "0.0.0.0 ads.com\r\n" in new
    off, _ = hm.compute_new_hosts(new, [], [], False)
    assert off == text


# ---------------------------------------------------------------------------
# Allowlist and domain cleanup
# ---------------------------------------------------------------------------

def test_allowlist_wins_exact_and_subdomains():
    domains = ["ads.example.com", "example.com", "cdn.example.com", "tracker.net", "good.org"]
    new, count = hm.compute_new_hosts(USER_HOSTS, domains, ["example.com", "GOOD.org"], True)
    blocked = hm.section_domains(new)
    assert blocked == ["tracker.net"]
    assert count == 1


def test_allowlist_parent_does_not_unblock_unrelated_suffix():
    # "ample.com" must not allowlist "example.com"
    out = hm.filter_domains(["example.com"], ["ample.com"])
    assert out == ["example.com"]


def test_dedupe_normalise_and_protected_names():
    domains = [
        "Ads.Example.com", "ads.example.com.", "https://ads.example.com/path",
        "*.wild.net", "localhost", "0.0.0.0", "127.0.0.1", "not a domain", "", "broadcasthost",
    ]
    assert hm.filter_domains(domains) == ["ads.example.com", "wild.net"]


def test_section_sorted_and_counted():
    section, count = hm.build_section(["b.com", "a.com", "b.com"])
    lines = section.splitlines()
    assert lines[0] == MARK_START and lines[-1] == MARK_END
    assert lines[3:5] == ["0.0.0.0 a.com", "0.0.0.0 b.com"]
    assert "# 2 domains blocked" in lines and count == 2


# ---------------------------------------------------------------------------
# Broken markers: never guess, never write
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("broken", [
    f"127.0.0.1 localhost\n{MARK_START}\n0.0.0.0 a.com\n",                 # no END
    f"127.0.0.1 localhost\n0.0.0.0 a.com\n{MARK_END}\n",                   # no START
    f"{MARK_END}\n0.0.0.0 a.com\n{MARK_START}\n",                          # reversed
    f"{MARK_START}\n{MARK_END}\n{MARK_START}\n{MARK_END}\n",               # duplicated
])
def test_malformed_markers_raise(broken):
    with pytest.raises(HostsFormatError):
        hm.compute_new_hosts(broken, ["x.com"], [], True)
    with pytest.raises(HostsFormatError):
        hm.compute_new_hosts(broken, ["x.com"], [], False)


def test_is_protection_active():
    on, _ = hm.compute_new_hosts(USER_HOSTS, ["a.com"], [], True)
    assert hm.is_protection_active(on)
    assert not hm.is_protection_active(USER_HOSTS)


def test_marker_with_surrounding_whitespace_is_recognised():
    text = f"  {MARK_START}  \n0.0.0.0 old.com\n\t{MARK_END}\n"
    new, _ = hm.compute_new_hosts(text, ["new.com"], [], True)
    assert "old.com" not in new and new.count(MARK_START) == 1
