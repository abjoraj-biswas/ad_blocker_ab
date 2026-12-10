"""The real Chrome bridge, with its data in a temp folder and a fake GitHub.
Started by Chromium in chrome-extension/scripts/test-update.mjs:

    python sandbox_host.py BASE_FOLDER GITHUB_URL chrome-extension://…
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import native_host  # noqa: E402
import platform_base  # noqa: E402
import updater  # noqa: E402
from fake_github import REPO  # noqa: E402


class Sandbox(platform_base.Platform):
    def config_base(self) -> Path:
        return Path(sys.argv[1])

    def open_path(self, path) -> None:
        (self.data_dir() / "opened.txt").write_text(str(path))


if __name__ == "__main__":
    base = sys.argv[2]
    source = updater.Source(api=f"{base}/repos/{REPO}", web=f"{base}/{REPO}",
                            hosts=frozenset({"127.0.0.1"}), schemes=frozenset({"http"}))
    real = updater.Updater
    updater.Updater = lambda data_dir, temp: real(data_dir, source, temp=Path(sys.argv[1]) / "temp")
    sys.exit(native_host.main(platform_base.install(Sandbox())))
