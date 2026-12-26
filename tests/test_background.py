import json
import socket
import subprocess
import sys
from pathlib import Path

from remotecode_mcp import config


def cli(*args):
    return subprocess.run([sys.executable, "-m", "remotecode_mcp", *args], capture_output=True,
                          text=True, encoding="utf-8", timeout=60, check=False)


def test_start_in_background_keeps_the_token(project):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    token = config.token(project)
    try:
        for _ in range(2):  # a restart must not change the key
            started = cli("start", str(project), "--mode", "direct", "--port", str(port))
            assert started.returncode == 0, started.stdout + started.stderr
            assert token in started.stdout
            assert token not in (config.state_dir(project) / "server.log").read_text()
            assert str(port) in cli("list").stdout
            assert "Stopped port" in cli("stop", str(project)).stdout
    finally:
        cli("stop", str(project))


def test_state_from_the_old_name_is_carried_over(tmp_path, monkeypatch):
    monkeypatch.delenv("REMOTECODE_HOME")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    old = tmp_path / ".projectmcp" / "abc"
    old.mkdir(parents=True)
    (old / "token").write_text("keep-me")
    assert (config.base_dir() / "abc" / "token").read_text() == "keep-me"


def test_old_config_file_still_works(project):
    (project / ".projectmcp.json").write_text(json.dumps({"port": 9123}))
    assert config.load(project)["port"] == 9123
