"""
single_instance.py: one running copy of the app at a time.

The first copy holds a lock (Platform.acquire_instance_lock: a file lock on
macOS, a named mutex on Windows) and listens on a localhost-only TCP port,
which it records in <data dir>/instance.port.

A second copy can't get the lock, so it connects to that port and sends
"show". The first copy then brings its window to the front, and the second
copy exits.
"""
from __future__ import annotations

import logging
import socket
import threading
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

PORT_FILE = "instance.port"
MESSAGE = b"show"


class InstanceServer:
    """Runs in the first copy: waits for "show" requests from later copies."""

    def __init__(self, data_dir: Path) -> None:
        self.port_file = Path(data_dir) / PORT_FILE
        self._sock: socket.socket | None = None

    def start(self, on_show: Callable[[], None]) -> int:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))  # localhost only, any free port
        sock.listen(4)
        self._sock = sock
        port = sock.getsockname()[1]
        self.port_file.write_text(str(port), encoding="ascii")

        def serve():
            while True:
                try:
                    conn, _ = sock.accept()
                except OSError:
                    return  # socket closed: app is quitting
                with conn:
                    conn.settimeout(2)
                    try:
                        if conn.recv(16).strip() == MESSAGE:
                            on_show()
                    except OSError:
                        pass

        threading.Thread(target=serve, name="instance-server", daemon=True).start()
        return port

    def close(self) -> None:
        if self._sock:
            self._sock.close()
            self._sock = None
        try:
            self.port_file.unlink()
        except OSError:
            pass


def notify_running(data_dir: Path, timeout: float = 2.0) -> bool:
    """Ask the running copy to show its window. True if it answered."""
    try:
        port = int((Path(data_dir) / PORT_FILE).read_text(encoding="ascii").strip())
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as s:
            s.sendall(MESSAGE)
        return True
    except (OSError, ValueError):
        return False
