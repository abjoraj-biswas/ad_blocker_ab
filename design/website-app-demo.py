#!/usr/bin/env python3
"""
website-app-demo.py: a throwaway Snip data folder for the website's Dashboard screenshot.

    python3 design/website-app-demo.py <empty folder>

Makes <folder>/hosts (a fake hosts file with 142,817 blocked domains) and
Snip's settings and statistics (2,418 blocked today, dark mode, last update
3 hours ago) under <folder>/Library/Application Support/Snip. Then run the
real app with that folder as its home, so nothing of yours is touched and no
password is asked: see design/website-images.sh.
"""
import json, sys, random
from datetime import datetime, timedelta
from pathlib import Path
repo, home = Path(__file__).resolve().parent.parent, Path(sys.argv[1])
sys.path.insert(0, str(repo / "desktop-shared"))
import hosts_manager, stats
data = home / "Library/Application Support/Snip"
data.mkdir(parents=True, exist_ok=True)
now = datetime.now()
settings = {"allowlist": ["github.com", "youtube.com", "bank.example.in"], "auto_update": False, "blocking_method": "hosts",
            "custom_block": [], "dns_fallback": ["1.1.1.1", "9.9.9.9"], "last_blocked_count": 142817,
            "last_update": (now - timedelta(hours=3, minutes=5)).isoformat(timespec="seconds"),
            "legacy_app_notice_shown": True, "protection_enabled": True,
            "source_counts": {"stevenblack": 142817}, "sources": {"adguard": False, "oisd_small": False, "stevenblack": True},
            "start_at_login": False, "theme": "dark"}
(data / "settings.json").write_text(json.dumps(settings, indent=2))
domains = [f"ads{i}.tracker{i % 97}.example" for i in range(142817)]
hosts = home / "hosts"
hosts.write_text("127.0.0.1 localhost\n" + hosts_manager.build_section(domains)[0])
db = stats.open_db(data)
rnd = random.Random(7)
for d in range(1, 120):
    db.record(dns={"doubleclick.net": rnd.randint(1200, 2600)}, when=now - timedelta(days=d))
db.record(dns={"doubleclick.net": 1400, "googlesyndication.com": 600, "scorecardresearch.com": 418}, when=now - timedelta(minutes=10))
db.mark_milestones_shown()
db.close()
print("today", stats.open_db(data).blocked_today())
