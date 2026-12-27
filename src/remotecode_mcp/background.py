"""Run the server detached, so the terminal stays free."""
import os
import subprocess
import sys
import time
from pathlib import Path

from rich.text import Text

from . import config, instances, ui


def log_path(root: Path) -> Path:
    return config.state_dir(root) / "server.log"


def tail(path: Path, lines: int = 30) -> list[str]:
    if not path.exists():
        return []
    with path.open("rb") as f:
        f.seek(max(f.seek(0, os.SEEK_END) - 20_000, 0))
        return f.read().decode("utf-8", errors="replace").splitlines()[-lines:]


def spawn(root: Path, mode: str, extra: list[str]):
    command = [sys.executable, "-m", "remotecode_mcp", mode, str(root), "--background", *extra]
    options: dict = {}
    if os.name == "nt":  # a hidden console of its own: closing this window does not stop it
        options["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}
    with log_path(root).open("wb") as log:
        return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log,
                                stderr=subprocess.STDOUT, env=env, **options)


def start(root: Path, mode: str, extra: list[str], public_url: str | None = None) -> bool:
    proc = spawn(root, mode, extra)
    try:
        with ui.out.status("[cyan]Starting...[/]") as status:
            while proc.poll() is None:
                live = instances.running(root)
                if live:
                    break
                last = tail(log_path(root), 1)
                if last:
                    status.update(Text(ui.clean(last[0])[:100], style="cyan"))
                time.sleep(0.3)
    except KeyboardInterrupt:
        ui.warn("Still starting in the background. Check with: remotecode status")
        return True
    live = instances.running(root)
    if live and proc.poll() is None:
        ui.running_panel(live["mode"], live["port"], config.token_in_use(root),
                         background=True, public_url=public_url)
        return True
    for line in tail(log_path(root)):
        ui.say(line)
    ui.error("The server did not start. The reason is above.")
    return False


def show_log(root: Path, follow: bool) -> None:
    path = log_path(root)
    if not path.exists():
        ui.warn("No log yet. Logs are kept for servers started with 'remotecode start'.")
        return
    for line in tail(path, 50):
        ui.say(line)
    if not follow:
        return
    with path.open("rb") as f:
        f.seek(0, os.SEEK_END)
        while True:
            data = f.readline()
            if data:
                ui.say(data.decode("utf-8", errors="replace").rstrip())
            else:
                time.sleep(0.5)
