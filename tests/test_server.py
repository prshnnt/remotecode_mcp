"""Starts the real program and talks to it over HTTP."""
import json
import socket
import subprocess
import sys
import urllib.error
import urllib.request

import pytest


def status(url, headers):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"}}}).encode()
    headers = {"Content-Type": "application/json",
               "Accept": "application/json, text/event-stream", **headers}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(url, body, headers), timeout=10) as response:
            return response.status
    except urllib.error.HTTPError as e:
        return e.code


@pytest.fixture
def running(project):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen(
        [sys.executable, "-m", "remotecode_mcp", "direct", str(project), "--port", str(port), "--json",
         "--parent-pipe", "--allow-host", "demo.example", "--allow-origin", "https://agent.example"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    for line in proc.stdout:
        if line.startswith("REMOTECODE_READY "):
            break
    else:
        pytest.fail("server did not start")
    yield json.loads(line.split(" ", 1)[1])
    proc.stdin.close()
    assert proc.wait(timeout=20) == 0


def test_access_rules(running):
    url, good = running["url"], {"Authorization": "Bearer " + running["token"]}
    assert status(url, good) == 200
    assert status(url, {}) == 401
    assert status(url, {"Authorization": "Bearer wrong"}) == 401
    assert status(url, {**good, "Host": "demo.example"}) == 200
    assert status(url, {**good, "Host": "evil.example"}) == 421
    assert status(url, {**good, "Origin": "https://agent.example"}) == 200
    assert status(url, {**good, "Origin": "https://evil.example"}) == 403
