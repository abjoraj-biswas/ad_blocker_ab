"""A tiny GitHub for the update tests: the release API (with ETag and rate
limits) and the release's files (with redirects, ranges and interruptions).

As a program it also serves https, for the Chrome extension's browser test
(chrome-extension/scripts/test-update.mjs):

    python fake_github.py --assets DIR --version 1.6.0 --cert cert.pem --key key.pem

prints one line of JSON with both ports, then serves until it's stopped."""
from __future__ import annotations

import hashlib
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = "abjoraj-biswas/snip"


class FakeGitHub:
    def __init__(self, tls: tuple[str, str] | None = None):
        self.releases: list[dict] = []
        self.files: dict[str, bytes] = {}       # "v1.6.0/name" -> content
        self.requests: list[tuple[str, dict]] = []
        self.fail: tuple[int, dict] | None = None  # answer every API call with this
        self.cut_after: list[int] = []          # drop the next downloads after n bytes
        self.redirect_to: str | None = None
        self.ranges = True
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def reply(self, code, body=b"", headers=None):
                self.send_response(code)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                fake.requests.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
                path = self.path.split("?")[0]
                if path.startswith(f"/repos/{REPO}/releases"):
                    return self.api(path.endswith("/latest"))
                m = re.match(rf"^/{REPO}/releases/download/(.+)$", path)
                if m:
                    return self.reply(302, headers={"Location": fake.redirect_to or f"{fake.base}/cdn/{m.group(1)}"})
                if path.startswith("/cdn/"):
                    return self.file(path[5:])
                self.reply(404)

            def api(self, latest):
                if fake.fail:
                    return self.reply(fake.fail[0], b"{}", fake.fail[1])
                if latest:
                    ready = [r for r in fake.releases if not r["draft"] and not r["prerelease"]]
                    if not ready:
                        return self.reply(404, b'{"message":"Not Found"}')
                    data = ready[0]
                else:
                    data = fake.releases
                body = json.dumps(data).encode()
                etag = f'W/"{hashlib.sha256(body).hexdigest()[:16]}"'
                if self.headers.get("If-None-Match") == etag:
                    return self.reply(304, headers={"ETag": etag})
                self.reply(200, body, {"ETag": etag, "Content-Type": "application/json"})

            def file(self, name):
                data = fake.files.get(name)
                if data is None:
                    return self.reply(404)
                start = 0
                m = re.match(r"bytes=(\d+)-$", self.headers.get("Range") or "")
                if m and fake.ranges:
                    start = int(m.group(1))
                self.send_response(206 if start else 200)
                if start:
                    self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
                self.send_header("Content-Length", str(len(data) - start))
                self.end_headers()
                cut = fake.cut_after.pop(0) if fake.cut_after and not name.endswith(".txt") else None
                self.wfile.write(data[start:] if cut is None else data[start:start + cut])
                if cut is not None:
                    self.close_connection = True

        self.servers = [ThreadingHTTPServer(("127.0.0.1", 0), Handler)]
        self.base = f"http://127.0.0.1:{self.servers[0].server_port}"
        if tls:
            import ssl
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(*tls)
            s = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            s.socket = ctx.wrap_socket(s.socket, server_side=True)
            self.servers.append(s)
        for s in self.servers:
            s.daemon_threads = True
            threading.Thread(target=s.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        for s in self.servers:
            s.shutdown()
            s.server_close()

    def add(self, version: str, files: dict[str, bytes], sums: str | None = "good", **extra) -> dict:
        """Publish a release. sums: "good", "wrong" (other checksums) or None."""
        files = dict(files)
        if sums:
            files["SHA256SUMS.txt"] = "".join(
                f"{hashlib.sha256(d if sums == 'good' else d + b'x').hexdigest()}  {n}\n"
                for n, d in files.items()).encode()
        for n, d in files.items():
            self.files[f"v{version}/{n}"] = d
        release = {
            "tag_name": f"v{version}", "draft": False, "prerelease": False,
            "html_url": f"https://github.com/{REPO}/releases/tag/v{version}",
            "body": f"## What's new in {version}\n- **Faster** [updates](https://evil.example/x.exe)\n",
            "assets": [{"name": n, "size": len(d), "state": "uploaded",
                        "browser_download_url": f"{self.base}/{REPO}/releases/download/v{version}/{n}"}
                       for n, d in files.items()], **extra}
        self.releases.insert(0, release)
        return release

    def source(self):
        import updater
        return updater.Source(api=f"{self.base}/repos/{REPO}", web=f"{self.base}/{REPO}",
                              hosts=frozenset({"127.0.0.1"}), schemes=frozenset({"http"}))


if __name__ == "__main__":
    import argparse
    import sys
    from pathlib import Path
    a = argparse.ArgumentParser()
    for name in ("--assets", "--version", "--cert", "--key"):
        a.add_argument(name, required=True)
    a.add_argument("--sums", default="good")
    args = a.parse_args()
    gh = FakeGitHub((args.cert, args.key))
    gh.add(args.version, {p.name: p.read_bytes() for p in Path(args.assets).iterdir()}, sums=args.sums)
    print(json.dumps({"base": gh.base, "https": gh.servers[1].server_port}), flush=True)
    for line in sys.stdin:  # "sums good" / "sums wrong" publishes the files again; "fail 429"; "requests"
        command, _, value = line.strip().partition(" ")
        if command == "sums":
            gh.releases.clear()
            gh.add(args.version, {p.name: p.read_bytes() for p in Path(args.assets).iterdir()}, sums=value)
        elif command == "fail":
            gh.fail = (int(value), {"Retry-After": "120"}) if value != "0" else None
        print(json.dumps([[path, headers.get("if-none-match")] for path, headers in gh.requests]), flush=True)
