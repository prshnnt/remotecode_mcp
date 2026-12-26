"""Which servers are running, on which port, and how to ask one to stop.

Each running server keeps a small file fresh in its project's state folder. Stopping is a
request file in the same folder, so nothing new is exposed on the network and no process
is ever killed by its id.
"""
import json
import threading
import time
from pathlib import Path

from . import config

STALE_AFTER = 5.0  # seconds without a heartbeat means the server is gone


def _read(folder: Path) -> dict | None:
    path = folder / "running.json"
    try:
        if time.time() - path.stat().st_mtime > STALE_AFTER:
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def running(root: Path) -> dict | None:
    return _read(config.state_dir(root))


def all_running() -> list[dict]:
    base = config.base_dir()
    if not base.is_dir():
        return []
    found = (_read(folder) for folder in base.iterdir() if folder.is_dir())
    return sorted((item for item in found if item), key=lambda item: item["port"])


class Tracker:
    """Announces a running server, and calls stop() when someone asks it to stop."""

    def __init__(self, root: Path, port: int, mode: str, stop):
        folder = config.state_dir(root)
        self.info, self.stop_file = folder / "running.json", folder / "stop"
        self.stop_file.unlink(missing_ok=True)  # left over from an earlier run
        self.info.write_text(json.dumps({"folder": str(root), "port": port, "mode": mode,
                                         "started": int(time.time())}), encoding="utf-8")
        self.stop, self.done = stop, threading.Event()
        self.thread = threading.Thread(target=self._watch, daemon=True)
        self.thread.start()

    def _watch(self) -> None:
        while not self.done.wait(0.5):
            if self.stop_file.exists():
                self.stop_file.unlink(missing_ok=True)
                self.stop()
            try:
                self.info.touch()
            except OSError:
                pass

    def close(self) -> None:
        self.done.set()
        self.thread.join(timeout=2)
        self.info.unlink(missing_ok=True)


def request_stop(folder: str, timeout: float = 20) -> bool:
    """Ask the server for this folder to stop; True once it has."""
    state = config.state_dir(Path(folder))
    (state / "stop").write_text("", encoding="utf-8")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _read(state) is None:
            return True
        time.sleep(0.2)
    return False
