"""The whole sign-in flow, against the real program."""
import base64
import hashlib
import json
import socket
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

import pytest
from test_server import status

from remotecode_mcp import config, oauth

PUBLIC = "https://demo.example"
REDIRECT = "https://agent.example/callback"
VERIFIER = "v" * 50
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
ASK = {"client_id": "remotecode", "redirect_uri": REDIRECT, "response_type": "code",
       "code_challenge": CHALLENGE, "code_challenge_method": "S256", "state": "s1"}


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def call(url, form=None, headers=None):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), Stay)
    data = urllib.parse.urlencode(form).encode() if form is not None else None
    try:
        with opener.open(urllib.request.Request(url, data, headers or {}), timeout=10) as r:
            return r.status, r.headers, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read().decode()


def start(project):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen(
        [sys.executable, "-m", "remotecode_mcp", "direct", str(project), "--port", str(port), "--json",
         "--parent-pipe", "--public-url", PUBLIC + "/mcp"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    for line in proc.stdout:
        if line.startswith("REMOTECODE_READY "):
            info = json.loads(line.split(" ", 1)[1])
            return proc, info["url"].removesuffix("/mcp"), info["token"]
    pytest.fail("server did not start")


def stop(proc):
    proc.stdin.close()
    assert proc.wait(timeout=20) == 0


def approve(base, token, **changes):
    form = {**ASK, "access_token": token, "action": "allow", **changes}
    return call(base + "/authorize", form, {"Origin": PUBLIC})


def code_from(headers):
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(headers["location"]).query))["code"]


def exchange(base, token, code, **changes):
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
            "code_verifier": VERIFIER, "client_id": "remotecode",
            "client_secret": oauth.client_secret(token), **changes}
    result = call(base + "/token", form)
    return result[0], json.loads(result[2])


def test_sign_in(project):
    proc, base, token = start(project)
    try:
        code, headers, _ = call(base + "/mcp")
        assert code == 401 and PUBLIC + "/.well-known/" in headers["www-authenticate"]
        meta = json.loads(call(base + "/.well-known/oauth-protected-resource/mcp")[2])
        assert meta == {"resource": PUBLIC + "/mcp", "authorization_servers": [PUBLIC],
                        "bearer_methods_supported": ["header"]}
        server = json.loads(call(base + "/.well-known/oauth-authorization-server")[2])
        assert server["token_endpoint"] == PUBLIC + "/token"

        code, _, text = call(base + "/authorize?" + urllib.parse.urlencode(ASK))
        assert code == 200 and "agent.example" in text and token not in text
        assert approve(base, "wrong")[0] == 401
        assert approve(base, token, redirect_uri="http://evil.example/x")[0] == 400
        assert approve(base, token, code_challenge_method="plain")[0] == 400

        code, headers, _ = approve(base, token)
        assert code == 302 and headers["location"].startswith(REDIRECT + "?code=")
        assert "state=s1" in headers["location"]
        first = code_from(headers)
        assert exchange(base, token, first, client_secret="no")[0] == 401
        code, issued = exchange(base, token, first)
        assert code == 200
        assert exchange(base, token, first)[0] == 400  # one use only
        other = code_from(approve(base, token)[1])
        assert exchange(base, token, other, code_verifier="x" * 50)[0] == 400

        bearer = {"Authorization": "Bearer " + issued["access_token"]}
        assert status(base + "/mcp", bearer) == 200
        assert status(base + "/mcp", {**bearer, "Host": "demo.example"}) == 200
        assert status(base + "/mcp", {"Authorization": "Bearer " + token}) == 200  # key still works
        refresh = {"grant_type": "refresh_token", "refresh_token": issued["refresh_token"]}
        assert status(base + "/mcp", {"Authorization": "Bearer " + issued["refresh_token"]}) == 401
    finally:
        stop(proc)

    proc, base, token = start(project)  # a restart does not sign the agent out
    try:
        assert status(base + "/mcp", bearer) == 200
        basic = base64.b64encode(f"remotecode:{oauth.client_secret(token)}".encode()).decode()
        code, _, text = call(base + "/token", refresh, {"Authorization": "Basic " + basic})
        assert code == 200 and json.loads(text)["access_token"] != issued["access_token"]
    finally:
        stop(proc)

    config.rotate_token(project)  # a new key signs everyone out
    proc, base, token = start(project)
    try:
        assert status(base + "/mcp", bearer) == 401
        assert exchange(base, token, "", **refresh)[0] == 400
    finally:
        stop(proc)


@pytest.mark.parametrize("uri,allowed", [
    ("https://claude.ai/api/mcp/auth_callback", True),
    ("http://localhost:1234/cb", True),
    ("cursor://anysphere.cursor/callback", True),
    ("http://evil.example/cb", False),
    ("javascript:alert(1)", False),
    ("https://a.example/cb#x", False),
    ("https://a.example/\r\nSet-Cookie: x", False),
])
def test_redirects(uri, allowed):
    assert oauth.redirect_allowed(uri) is allowed


def test_public_url(project):
    cfg = config.load(project)
    assert config.public_url(project, cfg) is None
    assert config.public_url(project, cfg, "https://demo.example/mcp/") == PUBLIC
    assert config.public_url(project, cfg) == PUBLIC  # remembered
    assert config.public_url(project, cfg, "off") is None
    assert config.public_url(project, cfg) is None
    for bad in ("http://demo.example", "demo.example", "https://demo.example/path", "https://u@demo.example"):
        with pytest.raises(config.ConfigError):
            config.public_url(project, cfg, bad)
