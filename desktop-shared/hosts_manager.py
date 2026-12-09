"""
hosts_manager.py: pure logic for MyAdBlocker's section of the hosts file.

Nothing in here touches the disk or the OS: every function takes text and
returns text. That keeps it easy to test and guarantees the "only edit our
section" rule is enforced in one place.

Our section looks like this::

    # >>> MyAdBlocker START
    # Managed by MyAdBlocker. Do not edit by hand; changes are overwritten.
    0.0.0.0 ads.example.com
    0.0.0.0 tracker.example.net
    # >>> MyAdBlocker END

Every line outside the START/END markers is preserved exactly (same bytes,
same order, same line endings).
"""
from __future__ import annotations

import re
from typing import Iterable

MARK_START = "# >>> MyAdBlocker START"
MARK_END = "# >>> MyAdBlocker END"
SINK_IP = "0.0.0.0"
HEADER = "# Managed by MyAdBlocker. Do not edit by hand; changes are overwritten."

# Names that must never be redirected, or the machine stops working properly.
PROTECTED_NAMES = frozenset({
    "localhost", "localhost.localdomain", "local", "broadcasthost",
    "ip6-localhost", "ip6-loopback", "ip6-localnet", "ip6-mcastprefix",
    "ip6-allnodes", "ip6-allrouters", "ip6-allhosts", "0.0.0.0",
})

_DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)(?!-)[a-z0-9_-]{1,63}(?:\.[a-z0-9_-]{1,63})+$"
)
_IP_RE = re.compile(r"^(?:\d{1,3}(?:\.\d{1,3}){3}|[0-9a-f:]*:[0-9a-f:.]*)$", re.I)


class HostsFormatError(Exception):
    """The hosts file has broken/duplicated MyAdBlocker markers.

    We refuse to guess what the user meant, so nothing is written.
    """


# ---------------------------------------------------------------------------
# Domain helpers
# ---------------------------------------------------------------------------

def normalize_domain(value: str) -> str | None:
    """Turn user input into a bare lowercase domain, or None if invalid.

    Accepts things like "https://www.Example.com/path", "*.ads.net",
    "tracker.org." and returns "www.example.com", "ads.net", "tracker.org".
    (We keep "www." here: in a hosts file www.x.com and x.com are different
    entries and both may need blocking.)
    """
    if not isinstance(value, str):
        return None
    s = value.strip().lower()
    if not s:
        return None
    s = re.sub(r"^[a-z][a-z0-9+.-]*://", "", s)  # strip scheme
    s = s.split("/", 1)[0].split("?", 1)[0]
    s = s.rsplit("@", 1)[-1]  # strip user:pass@
    if s.count(":") == 1:  # strip :port (but leave IPv6 alone)
        s = s.split(":", 1)[0]
    s = s.removeprefix("*.").strip(".")
    if s in PROTECTED_NAMES or _IP_RE.match(s):
        return None
    return s if _DOMAIN_RE.match(s) else None


def is_allowlisted(domain: str, allow: set[str]) -> bool:
    """True if `domain` or any parent domain of it is in `allow`.

    Allowlisting "example.com" therefore also protects "cdn.example.com".
    """
    parts = domain.split(".")
    return any(".".join(parts[i:]) in allow for i in range(len(parts) - 1))


def filter_domains(domains: Iterable[str], allowlist: Iterable[str] = ()) -> list[str]:
    """Normalise, dedupe, drop allowlisted/protected entries, and sort."""
    allow = {d for d in (normalize_domain(a) for a in allowlist) if d}
    result = set()
    for raw in domains:
        d = normalize_domain(raw)
        if d and not is_allowlisted(d, allow):
            result.add(d)
    return sorted(result)


# ---------------------------------------------------------------------------
# Line handling
# ---------------------------------------------------------------------------

def detect_newline(text: str) -> str:
    """Return the file's dominant line ending ("\\r\\n" or "\\n")."""
    crlf = text.count("\r\n")
    lf = text.count("\n") - crlf
    return "\r\n" if crlf > lf else "\n"


def split_lines(text: str) -> list[str]:
    """Split into lines that KEEP their line endings, so joining them gives
    back exactly the original text."""
    if not text:
        return []
    parts = text.split("\n")
    lines = [p + "\n" for p in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines


def find_section(lines: list[str]) -> tuple[int, int] | None:
    """Return (start_index, end_index) of our section, or None if absent.

    Raises HostsFormatError for anything ambiguous: duplicate markers, an END
    without a START, a START without an END, or END before START.
    """
    starts = [i for i, ln in enumerate(lines) if ln.strip() == MARK_START]
    ends = [i for i, ln in enumerate(lines) if ln.strip() == MARK_END]
    if not starts and not ends:
        return None
    if len(starts) != 1 or len(ends) != 1:
        raise HostsFormatError(
            f"Found {len(starts)} START and {len(ends)} END MyAdBlocker markers "
            "in the hosts file (expected exactly one of each)."
        )
    start, end = starts[0], ends[0]
    if end < start:
        raise HostsFormatError("The MyAdBlocker END marker comes before the START marker.")
    return start, end


def build_section(domains: Iterable[str], allowlist: Iterable[str] = (),
                  newline: str = "\n") -> tuple[str, int]:
    """Build our marked section. Returns (section_text, domain_count).

    The allowlist always wins over the block list.
    """
    clean = filter_domains(domains, allowlist)
    out = [MARK_START, HEADER, f"# {len(clean)} domains blocked"]
    out += [f"{SINK_IP} {d}" for d in clean]
    out.append(MARK_END)
    return newline.join(out) + newline, len(clean)


def replace_section(text: str, section: str | None) -> str:
    """Return `text` with our section replaced by `section`.

    - section is None -> our section is removed.
    - no existing section -> `section` is appended at the end of the file.
    - Lines outside our markers are never modified.
    """
    lines = split_lines(text)
    found = find_section(lines)

    if found is not None:
        start, end = found
        before, after = lines[:start], lines[end + 1:]
        middle = [section] if section else []
        return "".join(before + middle + after)

    if section is None:
        return text  # nothing to remove
    # Append, making sure the user's last line keeps its own line.
    prefix = text
    if prefix and not prefix.endswith("\n"):
        prefix += detect_newline(text)
    return prefix + section


def compute_new_hosts(current: str, domains: Iterable[str], allowlist: Iterable[str],
                      enabled: bool) -> tuple[str, int]:
    """Compute the full new hosts file contents.

    Returns (new_text, blocked_count). When `enabled` is False our section is
    removed and the count is 0. The result is re-parsed to make sure it has
    exactly one well-formed section (or none) before anyone writes it.
    """
    newline = detect_newline(current) if current else "\n"
    if enabled:
        section, count = build_section(domains, allowlist, newline)
    else:
        section, count = None, 0
    new_text = replace_section(current, section)

    # Self-check: never hand back something we couldn't parse again.
    found = find_section(split_lines(new_text))
    if enabled and found is None:
        raise HostsFormatError("Internal error: section missing after update.")
    if not enabled and found is not None:
        raise HostsFormatError("Internal error: section still present after removal.")
    return new_text, count


def section_domains(text: str) -> list[str] | None:
    """Domains currently inside our section, or None if there is no section."""
    lines = split_lines(text)
    found = find_section(lines)
    if found is None:
        return None
    start, end = found
    result = []
    for ln in lines[start + 1:end]:
        parts = ln.split("#", 1)[0].split()
        if len(parts) >= 2:
            result.extend(parts[1:])
    return result


def is_protection_active(text: str) -> bool:
    """True if the hosts text contains our section (protection is on)."""
    try:
        return section_domains(text) is not None
    except HostsFormatError:
        return False
