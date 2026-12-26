import json
import os
import subprocess
import sys
import time

from remotecode_mcp import config, instances


def cli(*args):
    return subprocess.run([sys.executable, "-m", "remotecode_mcp", *args], capture_output=True,
                          text=True, timeout=60, check=False)


def start(project, port):
    proc = subprocess.Popen(
        [sys.executable, "-m", "remotecode_mcp", "direct", str(project), "--port", str(port), "--json"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
    assert any(line.startswith("REMOTECODE_READY ") for line in iter(proc.stdout.readline, ""))
    return proc


def free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_list_then_stop_by_port(project):
    port = free_port()
    proc = start(project, port)
    try:
        [item] = json.loads(cli("list", "--json").stdout)
        assert (item["port"], item["mode"], item["folder"]) == (port, "direct", str(project))
        second = cli("direct", str(project))
        assert second.returncode and "Already running" in second.stderr
        assert f"Stopped port {port}" in cli("stop", "--port", str(port)).stdout
        assert proc.wait(timeout=20) == 0
        assert instances.all_running() == []
    finally:
        proc.kill()


def test_crashed_server_is_not_listed(project):
    info = config.state_dir(project) / "running.json"
    info.write_text(json.dumps({"folder": str(project), "port": 1, "mode": "direct"}))
    assert instances.running(project)
    old = time.time() - 60
    os.utime(info, (old, old))
    assert instances.all_running() == []


def test_stop_when_nothing_runs_even_with_broken_settings(project):
    (project / config.CONFIG_NAME).write_text("{")
    assert "Nothing to stop" in cli("stop", str(project)).stdout
