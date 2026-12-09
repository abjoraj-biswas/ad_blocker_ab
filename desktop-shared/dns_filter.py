"""
dns_filter.py: a small local DNS server that blocks ad domains and counts
every blocked lookup. No third-party packages.

How it fits in (Settings → Blocking method → DNS filter):
  * The computer's DNS is pointed at 127.0.0.1 / ::1 (done by the platform:
    networksetup on macOS, Set-DnsClientServerAddress on Windows).
  * This server answers blocked names with 0.0.0.0 / :: (exactly like the
    hosts file would) and forwards everything else to the real DNS servers
    of the network you're on.
  * It blocks the same domains as the hosts-file method (blocklists + your
    custom list, minus the allowlist), so switching methods changes nothing
    about what's blocked, only that each block is now counted.

The service runs separately from the window (a LaunchDaemon on macOS, a
SYSTEM scheduled task on Windows) and is restarted automatically if it
stops, because while the system DNS points here, no names resolve without it.
"""
from __future__ import annotations

import ipaddress
import logging
import socket
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable, Iterable

log = logging.getLogger(__name__)

TYPE_A, TYPE_AAAA, TYPE_ANY = 1, 28, 255
CLASS_IN = 1
RCODE_SERVFAIL, RCODE_FORMERR = 2, 1
BLOCK_TTL = 60
HEALTH_NAME = "health.snip.internal"  # answered by us: proves the filter is up
HEALTH_IP = "127.0.0.9"
UPSTREAM_TIMEOUT = 2.0
COUNT_DEDUPE_SECONDS = 2.0  # A + AAAA + HTTPS lookups for one name count once


@dataclass
class Question:
    id: int
    flags: int
    name: str      # lower-case, no trailing dot
    qtype: int
    qclass: int
    end: int       # offset just after the question section


def parse_question(data: bytes) -> Question | None:
    """Parse the header and first question of a DNS query (None if malformed)."""
    if len(data) < 12:
        return None
    qid, flags, qdcount = struct.unpack("!HHH", data[:6])
    if flags & 0x8000 or qdcount < 1:  # a response, or no question
        return None
    labels, i = [], 12
    while True:
        if i >= len(data):
            return None
        n = data[i]
        if n == 0:
            i += 1
            break
        if n & 0xC0 or i + 1 + n > len(data):  # no compression in a question
            return None
        labels.append(data[i + 1:i + 1 + n])
        i += 1 + n
        if i > 270:
            return None
    if i + 4 > len(data):
        return None
    qtype, qclass = struct.unpack("!HH", data[i:i + 4])
    try:
        name = b".".join(labels).decode("ascii").lower()
    except UnicodeDecodeError:
        return None
    return Question(qid, flags, name, qtype, qclass, i + 4)


def build_query(name: str, qtype: int = TYPE_A, qid: int = 0x4D41) -> bytes:
    """A standard recursive query (used for health checks and tests)."""
    q = b"".join(bytes([len(p)]) + p.encode("ascii") for p in name.strip(".").split(".")) + b"\0"
    return struct.pack("!HHHHHH", qid, 0x0100, 1, 0, 0, 0) + q + struct.pack("!HH", qtype, CLASS_IN)


def _reply_header(q: Question, rcode: int, ancount: int) -> bytes:
    opcode_rd = q.flags & 0x7900  # keep opcode + RD
    flags = 0x8000 | opcode_rd | 0x0080 | rcode  # QR, RA
    return struct.pack("!HHHHHH", q.id, flags, 1, ancount, 0, 0)


def build_blocked_response(data: bytes, q: Question, ip4: str = "0.0.0.0", ip6: str = "::") -> bytes:
    """0.0.0.0 for A, :: for AAAA, and an empty NOERROR answer for every other
    type (HTTPS, MX, …), so apps fall back to A/AAAA and get the sink address."""
    question = data[12:q.end]
    answer = b""
    if q.qclass == CLASS_IN and q.qtype in (TYPE_A, TYPE_AAAA):
        rdata = (ipaddress.IPv4Address(ip4).packed if q.qtype == TYPE_A
                 else ipaddress.IPv6Address(ip6).packed)
        answer = struct.pack("!HHHIH", 0xC00C, q.qtype, CLASS_IN, BLOCK_TTL, len(rdata)) + rdata
    return _reply_header(q, 0, 1 if answer else 0) + question + answer


def build_error_response(data: bytes, q: Question, rcode: int = RCODE_SERVFAIL) -> bytes:
    return _reply_header(q, rcode, 0) + data[12:q.end]


def parse_answer_ips(resp: bytes) -> list[str]:
    """IP addresses in the answer section of a response (A/AAAA only)."""
    q = parse_question(resp[:2] + b"\x00\x00" + resp[4:])  # parse as if it were a query
    if q is None:
        return []
    ancount = struct.unpack("!H", resp[6:8])[0]
    i, out = q.end, []
    for _ in range(ancount):
        if i >= len(resp):
            break
        if resp[i] & 0xC0 == 0xC0:
            i += 2
        else:
            while i < len(resp) and resp[i]:
                i += 1 + resp[i]
            i += 1
        if i + 10 > len(resp):
            break
        rtype, _cls, _ttl, rdlen = struct.unpack("!HHIH", resp[i:i + 10])
        rdata = resp[i + 10:i + 10 + rdlen]
        if rtype == TYPE_A and rdlen == 4:
            out.append(str(ipaddress.IPv4Address(rdata)))
        elif rtype == TYPE_AAAA and rdlen == 16:
            out.append(str(ipaddress.IPv6Address(rdata)))
        i += 10 + rdlen
    return out


def is_loopback(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip.split("%")[0]).is_loopback
    except ValueError:
        return True  # not an address at all: never use it


def query(server: str, name: str, qtype: int = TYPE_A, port: int = 53,
          timeout: float = 1.0) -> list[str] | None:
    """Ask `server` for `name`. Returns the IPs, or None if no answer came."""
    fam = socket.AF_INET6 if ":" in server else socket.AF_INET
    with socket.socket(fam, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        try:
            s.sendto(build_query(name, qtype), (server, port))
            data, _ = s.recvfrom(4096)
        except OSError:
            return None
    return parse_answer_ips(data)


def health_check(port: int = 53, timeout: float = 1.0) -> bool:
    """True if our DNS filter is answering on this computer."""
    return query("127.0.0.1", HEALTH_NAME, port=port, timeout=timeout) == [HEALTH_IP]


# ---------------------------------------------------------------------------
# The filter
# ---------------------------------------------------------------------------

class DnsFilter:
    """Decides what to do with each query. Thread-safe."""

    def __init__(self, upstreams: Callable[[], list[str]],
                 on_blocked: Callable[[str], None] | None = None,
                 upstream_port: int = 53) -> None:
        self._blocked: frozenset[str] = frozenset()
        self.enabled = True
        self.upstreams = upstreams
        self.on_blocked = on_blocked
        self.upstream_port = upstream_port
        self._recent: dict[str, float] = {}
        self._lock = threading.Lock()

    def set_blocked(self, domains: Iterable[str]) -> None:
        self._blocked = frozenset(domains)

    @property
    def blocked_count(self) -> int:
        return len(self._blocked)

    def is_blocked(self, name: str) -> bool:
        # Exact match, like the hosts file (the blocklists list each subdomain).
        return self.enabled and name in self._blocked

    def _count(self, name: str) -> None:
        if not self.on_blocked:
            return
        now = time.monotonic()
        with self._lock:
            last = self._recent.get(name)
            self._recent[name] = now
            if len(self._recent) > 5000:  # forget old entries
                cutoff = now - COUNT_DEDUPE_SECONDS
                self._recent = {k: v for k, v in self._recent.items() if v > cutoff}
        if last is None or now - last > COUNT_DEDUPE_SECONDS:
            self.on_blocked(name)

    def handle(self, data: bytes, tcp: bool = False) -> bytes | None:
        q = parse_question(data)
        if q is None:
            return None  # not a query we understand: drop it
        if q.name == HEALTH_NAME:
            return build_blocked_response(data, q, ip4=HEALTH_IP, ip6="::1")
        if q.qclass == CLASS_IN and self.is_blocked(q.name):
            self._count(q.name)
            return build_blocked_response(data, q)
        return self.forward(data, q, tcp)

    def forward(self, data: bytes, q: Question, tcp: bool = False) -> bytes:
        servers = [s for s in self.upstreams() if not is_loopback(s)]
        for server in servers:
            try:
                resp = (self._forward_tcp if tcp else self._forward_udp)(data, server)
            except OSError:
                continue
            if resp and resp[:2] == data[:2]:
                return resp
        log.debug("No upstream answered for %s (tried %s)", q.name, servers)
        return build_error_response(data, q)

    def _forward_udp(self, data: bytes, server: str) -> bytes:
        fam = socket.AF_INET6 if ":" in server else socket.AF_INET
        with socket.socket(fam, socket.SOCK_DGRAM) as s:
            s.settimeout(UPSTREAM_TIMEOUT)
            s.sendto(data, (server, self.upstream_port))
            deadline = time.monotonic() + UPSTREAM_TIMEOUT
            while time.monotonic() < deadline:
                resp, _ = s.recvfrom(65535)
                if resp[:2] == data[:2]:
                    return resp
        raise TimeoutError

    def _forward_tcp(self, data: bytes, server: str) -> bytes:
        with socket.create_connection((server, self.upstream_port), timeout=UPSTREAM_TIMEOUT) as s:
            s.sendall(struct.pack("!H", len(data)) + data)
            return _recv_tcp_message(s)


def _recv_exact(s: socket.socket, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = s.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("closed")
        buf += chunk
    return buf


def _recv_tcp_message(s: socket.socket) -> bytes:
    (length,) = struct.unpack("!H", _recv_exact(s, 2))
    return _recv_exact(s, length)


# ---------------------------------------------------------------------------
# The server (UDP + TCP, IPv4 + IPv6, loopback only)
# ---------------------------------------------------------------------------

class DnsServer:
    """Listens on 127.0.0.1 and ::1 only, never on the network."""

    def __init__(self, dns_filter: DnsFilter, port: int = 53,
                 hosts: tuple[str, ...] = ("127.0.0.1", "::1")) -> None:
        self.filter = dns_filter
        self.port = port
        self.hosts = hosts
        self.sockets: list[tuple[socket.socket, bool]] = []  # (socket, is_tcp)
        self._pool = ThreadPoolExecutor(max_workers=48, thread_name_prefix="dns")
        self._stop = threading.Event()

    def bind(self) -> "DnsServer":
        """Open the listening sockets (needs root for port 53 on macOS)."""
        for host in self.hosts:
            fam = socket.AF_INET6 if ":" in host else socket.AF_INET
            try:
                u = socket.socket(fam, socket.SOCK_DGRAM)
                u.bind((host, self.port))
                if self.port == 0:  # tests: any free port, then TCP uses the same one
                    self.port = u.getsockname()[1]
                t = socket.socket(fam, socket.SOCK_STREAM)
                t.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                t.bind((host, self.port))
                t.listen(64)
            except OSError:
                if host == self.hosts[0]:
                    raise  # IPv4 loopback is required
                log.warning("Couldn't listen on [%s]:%d; IPv6 DNS not filtered", host, self.port)
                continue
            self.sockets += [(u, False), (t, True)]
        return self

    def start(self) -> "DnsServer":
        for sock, is_tcp in self.sockets:
            target = self._serve_tcp if is_tcp else self._serve_udp
            threading.Thread(target=target, args=(sock,), daemon=True,
                             name=f"dns-{'tcp' if is_tcp else 'udp'}").start()
        return self

    def _serve_udp(self, sock: socket.socket) -> None:
        while not self._stop.is_set():
            try:
                data, addr = sock.recvfrom(4096)
            except OSError:
                return
            self._pool.submit(self._answer_udp, sock, data, addr)

    def _answer_udp(self, sock, data, addr) -> None:
        try:
            resp = self.filter.handle(data)
            if resp:
                if len(resp) > 512 and not _has_edns(data):
                    resp = _truncated(resp, data)  # client retries over TCP
                sock.sendto(resp, addr)
        except Exception:  # noqa: BLE001 (one bad query must not stop the server)
            log.exception("DNS query failed")

    def _serve_tcp(self, sock: socket.socket) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = sock.accept()
            except OSError:
                return
            self._pool.submit(self._answer_tcp, conn)

    def _answer_tcp(self, conn: socket.socket) -> None:
        with conn:
            conn.settimeout(5)
            try:
                while True:
                    data = _recv_tcp_message(conn)
                    resp = self.filter.handle(data, tcp=True)
                    if not resp:
                        return
                    conn.sendall(struct.pack("!H", len(resp)) + resp)
            except (OSError, ConnectionError, struct.error):
                return

    def stop(self) -> None:
        self._stop.set()
        for sock, _ in self.sockets:
            try:
                sock.close()
            except OSError:
                pass
        self._pool.shutdown(wait=False, cancel_futures=True)


def _has_edns(query_data: bytes) -> bool:
    return len(query_data) >= 12 and struct.unpack("!H", query_data[10:12])[0] > 0


def _truncated(resp: bytes, query_data: bytes) -> bytes:
    q = parse_question(query_data)
    if q is None:
        return resp[:512]
    hdr = bytearray(_reply_header(q, resp[3] & 0x0F, 0))
    hdr[2] |= 0x02  # TC bit
    return bytes(hdr) + query_data[12:q.end]
