"""Streamable HTTP server protected by a bearer token, or OAuth when a public URL is set."""
import hmac
import json
import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from mcp.server.transport_security import TransportSecuritySettings

from . import config, ui
from .instances import Tracker
from .oauth import OAuth
from .tools import build_server


class Guard:
    """Reject requests without the token, and requests from other web origins."""

    def __init__(self, app, token: str, origins=(), oauth=None):
        self.app, self.expected = app, f"Bearer {token}".encode()
        self.origins = set(origins)
        self.oauth = oauth

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close"})
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            origin = headers.get(b"origin", b"").decode("latin-1")
            local = urlsplit(origin).hostname in ("localhost", "127.0.0.1")
            if origin and not local and origin not in self.origins:
                return await reply(send, 403, "Forbidden origin")
            if self.oauth and await self.oauth.handle(scope, receive, send):
                return
            given = headers.get(b"authorization", b"")
            signed_in = self.oauth is not None and self.oauth.allows(given)
            if not signed_in and not hmac.compare_digest(given, self.expected):
                challenge = [(b"www-authenticate", self.oauth.challenge())] if self.oauth else []
                return await reply(send, 401, "Missing or wrong token", challenge)
        await self.app(scope, receive, send)


async def reply(send, status: int, message: str, headers=()):
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"text/plain"), *headers]})
    await send({"type": "http.response.body", "body": message.encode()})


def watch_parent(stop) -> None:
    """Call stop() when stdin closes, which means the launching app has gone."""
    def run():
        try:
            while sys.stdin.buffer.read(1024):
                pass
        finally:
            stop()
    threading.Thread(target=run, daemon=True).start()


def serve(root: Path, mode: str, token: str, port: int, host: str = "127.0.0.1",
          on_ready=None, parent_pipe: bool = False, hosts=(), origins=(),
          track: bool = False, public_url: str | None = None) -> None:
    oauth = None
    if public_url:
        oauth = OAuth(public_url, token, config.state_dir(root) / "oauth.json")
        hosts = [*hosts, urlsplit(public_url).netloc]
        origins = [*origins, public_url]
    security = None
    if host == "127.0.0.1" and (hosts or origins):
        local = ["127.0.0.1:*", "localhost:*"]
        security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=local + list(hosts),
            allowed_origins=[f"http://{h}" for h in local] + list(origins),
        )
    app = build_server(root, mode).streamable_http_app(host=host, transport_security=security)
    server = uvicorn.Server(uvicorn.Config(
        Guard(app, token, origins, oauth), host=host, port=port, log_level="warning",
        timeout_graceful_shutdown=3,
    ))
    def request_exit():
        server.should_exit = True

    if parent_pipe:
        watch_parent(request_exit)
    trackers = []

    def when_started():
        while not server.started and not server.should_exit:
            threading.Event().wait(0.1)
        if server.started:
            if track:
                (config.state_dir(root) / "token-in-use").write_text(token, encoding="utf-8")
                trackers.append(Tracker(root, port, mode, request_exit))
            if on_ready:
                on_ready()

    threading.Thread(target=when_started, daemon=True).start()
    try:
        server.run()
    finally:
        for tracker in trackers:
            tracker.close()


def announce(mode: str, port: int, token: str, output: str, public_url: str | None = None) -> None:
    """output: 'json' for the VS Code extension, 'quiet' in the background, else the screen."""
    if output == "json":
        url = f"http://127.0.0.1:{port}/mcp"
        print("REMOTECODE_READY " + json.dumps({"url": url, "token": token, "mode": mode}), flush=True)
    elif output == "quiet":  # never write the token to the log file
        print(f"Ready on port {port} ({mode} mode)", flush=True)
    else:
        ui.running_panel(mode, port, token, background=False, public_url=public_url)
