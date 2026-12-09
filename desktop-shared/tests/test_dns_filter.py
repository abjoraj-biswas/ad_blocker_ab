"""The local DNS filter (dns_filter.py) and its service (dns_service.py).
Runs real UDP/TCP servers on random high ports; nothing touches the system DNS."""
import socket
import struct
import threading

import pytest

import dns_filter as D


# ---- a fake upstream DNS server ---------------------------------------------

class FakeUpstream:
    """Answers every A query with 93.184.216.34 (UDP + TCP)."""

    def __init__(self):
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.bind(("127.0.0.2", 0)) if _has_127_0_0_2() else self.udp.bind(("127.0.0.1", 0))
        self.host, self.port = self.udp.getsockname()
        self.tcp = socket.socket()
        self.tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.tcp.bind((self.host, self.port))
        self.tcp.listen(5)
        self.queries = []
        threading.Thread(target=self._udp, daemon=True).start()
        threading.Thread(target=self._tcp, daemon=True).start()

    def answer(self, data):
        q = D.parse_question(data)
        self.queries.append(q.name)
        rdata = socket.inet_aton("93.184.216.34")
        return (struct.pack("!HHHHHH", q.id, 0x8180, 1, 1, 0, 0) + data[12:q.end]
                + struct.pack("!HHHIH", 0xC00C, 1, 1, 300, 4) + rdata)

    def _udp(self):
        while True:
            try:
                data, addr = self.udp.recvfrom(4096)
            except OSError:
                return
            self.udp.sendto(self.answer(data), addr)

    def _tcp(self):
        while True:
            try:
                conn, _ = self.tcp.accept()
            except OSError:
                return
            with conn:
                data = D._recv_tcp_message(conn)
                resp = self.answer(data)
                conn.sendall(struct.pack("!H", len(resp)) + resp)

    def close(self):
        self.udp.close()
        self.tcp.close()


def _has_127_0_0_2():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.2", 0))
        s.close()
        return True
    except OSError:
        return False


@pytest.fixture
def upstream():
    u = FakeUpstream()
    yield u
    u.close()


@pytest.fixture
def server(upstream, monkeypatch):
    counted = []
    # The filter never forwards to loopback in real use; let it reach the fake.
    monkeypatch.setattr(D, "is_loopback", lambda ip: False)
    f = D.DnsFilter(upstreams=lambda: [upstream.host], on_blocked=counted.append,
                    upstream_port=upstream.port)
    f.set_blocked({"ads.example.com", "tracker.net"})
    srv = D.DnsServer(f, port=0, hosts=("127.0.0.1",)).bind().start()
    srv.counted = counted
    yield srv
    srv.stop()


# ---- wire format ----------------------------------------------------------------

def test_parse_and_build_round_trip():
    q = D.parse_question(D.build_query("Ads.Example.COM.", D.TYPE_AAAA, qid=7))
    assert (q.id, q.name, q.qtype, q.qclass) == (7, "ads.example.com", D.TYPE_AAAA, 1)


@pytest.mark.parametrize("data", [b"", b"\x00" * 11, b"\x00\x01\x81\x80" + b"\x00" * 8,
                                  D.build_query("a.com")[:-3], b"\x00" * 12 + b"\xc0\x0c"])
def test_malformed_queries_are_rejected(data):
    assert D.parse_question(data) is None


def test_blocked_answers():
    for qtype, expect in ((D.TYPE_A, ["0.0.0.0"]), (D.TYPE_AAAA, ["::"]), (65, [])):
        data = D.build_query("ads.example.com", qtype)
        resp = D.build_blocked_response(data, D.parse_question(data))
        assert resp[:2] == data[:2] and resp[2] & 0x80  # same id, a response
        assert resp[3] & 0x0F == 0                      # NOERROR
        assert D.parse_answer_ips(resp) == expect


def test_truncation_sets_tc_bit():
    data = D.build_query("big.example")
    t = D._truncated(b"\x00" * 600, data)
    assert t[2] & 0x02 and len(t) <= 512


def test_loopback_detection():
    assert D.is_loopback("127.0.0.1") and D.is_loopback("::1") and D.is_loopback("nonsense")
    assert not D.is_loopback("192.168.1.1") and not D.is_loopback("2606:4700::1111")


# ---- the running server ---------------------------------------------------------

def test_blocks_counts_and_forwards(server, upstream):
    p = server.port
    assert D.query("127.0.0.1", "ads.example.com", port=p) == ["0.0.0.0"]
    assert D.query("127.0.0.1", "ads.example.com", D.TYPE_AAAA, port=p) == ["::"]
    assert D.query("127.0.0.1", "example.org", port=p) == ["93.184.216.34"]
    assert upstream.queries == ["example.org"]  # blocked names never leave the computer
    assert server.counted == ["ads.example.com"]  # A + AAAA for one page load = one block


def test_exact_match_like_the_hosts_file(server):
    assert D.query("127.0.0.1", "sub.ads.example.com", port=server.port) == ["93.184.216.34"]


def test_health_check(server):
    assert D.health_check(port=server.port)
    assert D.query("127.0.0.1", D.HEALTH_NAME, port=server.port) == [D.HEALTH_IP]


def test_tcp_queries(server):
    with socket.create_connection(("127.0.0.1", server.port), timeout=3) as s:
        for name, expect in (("tracker.net", ["0.0.0.0"]), ("example.org", ["93.184.216.34"])):
            q = D.build_query(name)
            s.sendall(struct.pack("!H", len(q)) + q)
            assert D.parse_answer_ips(D._recv_tcp_message(s)) == expect


def test_protection_off_passes_everything_through(server):
    server.filter.enabled = False
    assert D.query("127.0.0.1", "ads.example.com", port=server.port) == ["93.184.216.34"]
    assert server.counted == []


def test_no_upstream_gives_servfail_not_a_hang(monkeypatch):
    f = D.DnsFilter(upstreams=lambda: [])
    data = D.build_query("example.org")
    resp = f.handle(data)
    assert resp[3] & 0x0F == D.RCODE_SERVFAIL


def test_never_forwards_to_itself():
    f = D.DnsFilter(upstreams=lambda: ["127.0.0.1", "::1"])
    resp = f.handle(D.build_query("example.org"))
    assert resp[3] & 0x0F == D.RCODE_SERVFAIL  # loopback upstreams skipped: no loop


def test_listens_on_loopback_only(server):
    for sock, _ in server.sockets:
        assert sock.getsockname()[0] in ("127.0.0.1", "::1")


# ---- the service's config reload ------------------------------------------------

def test_service_config_follows_settings(plat, tmp_path):
    import blocklists
    import dns_service
    import settings as settings_mod
    blocklists.save_cache(["ads.example.com", "good.example.org"])
    s = settings_mod.load()
    s.update(protection_enabled=True, blocking_method="dns", allowlist=["example.org"],
             custom_block=["mine.example"])
    settings_mod.save(s)
    cfg = dns_service.Config(plat)
    assert cfg.reload_if_changed()
    assert cfg.enabled and cfg.domains == ["ads.example.com", "mine.example"]
    assert not cfg.reload_if_changed()  # unchanged files: no reload
    s["blocking_method"] = "hosts"
    settings_mod.save(s)
    import os
    os.utime(settings_mod.settings_path(), ns=(1, 1))
    assert cfg.reload_if_changed() and not cfg.enabled  # hosts method: pass-through


def test_upstreams_fall_back_and_skip_loopback(plat, monkeypatch):
    import dns_service
    cfg = dns_service.Config(plat)
    cfg.fallback = ["9.9.9.9"]
    monkeypatch.setattr(plat, "upstream_dns", lambda: ["127.0.0.1"], raising=False)
    assert dns_service.Upstreams(plat, cfg)() == ["9.9.9.9"]
    monkeypatch.setattr(plat, "upstream_dns", lambda: ["192.168.1.1"], raising=False)
    assert dns_service.Upstreams(plat, cfg)() == ["192.168.1.1"]
