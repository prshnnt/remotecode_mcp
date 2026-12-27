"""A small OAuth 2.1 server for agents that only offer "OAuth client ID / client secret".

One client, authorization code with PKCE. You approve a connection in the browser by
typing the access token, so the client ID and secret alone give no access.
"""
import base64
import hashlib
import hmac
import html
import json
import logging
import os
import secrets
import time
from pathlib import Path
from urllib.parse import parse_qsl, unquote_plus, urlencode, urlsplit

CLIENT_ID = "remotecode"
CODE_SECONDS = 300
ACCESS_SECONDS = 24 * 3600
REFRESH_SECONDS = 30 * 24 * 3600  # counted from the last use
MAX_BODY = 16_384
MAX_TOKENS = 50
LOOPBACK = ("localhost", "127.0.0.1", "::1")
APP_SCHEMES = ("cursor", "vscode", "vscode-insiders")

log = logging.getLogger("remotecode_mcp")


def client_secret(token: str) -> str:
    """Derived from the access token: stable across restarts, replaced by token --rotate."""
    mac = hmac.new(token.encode(), b"remotecode oauth client secret", hashlib.sha256)
    return base64.urlsafe_b64encode(mac.digest()).decode().rstrip("=")


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def redirect_allowed(uri: str) -> bool:
    try:
        parts = urlsplit(uri)
        host = parts.hostname
    except ValueError:
        return False
    if parts.fragment or any(c <= " " or c > "~" for c in uri):
        return False
    if parts.scheme == "https":
        return bool(host)
    if parts.scheme == "http":
        return host in LOOPBACK
    return parts.scheme in APP_SCHEMES


class OAuth:
    def __init__(self, public_url: str, token: str, store: Path):
        self.issuer, self.token, self.store = public_url, token, store
        self.secret = client_secret(token)
        self.codes: dict = {}  # code -> (redirect_uri, PKCE challenge, expiry)

    # ----- issued tokens (only their hashes are saved) -----

    def load(self) -> dict:
        try:
            data = json.loads(self.store.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if data.get("key") != digest(self.token):  # the access token was replaced
            data = {"key": digest(self.token), "access": {}, "refresh": {}}
        now = time.time()
        for kind in ("access", "refresh"):
            data[kind] = {k: v for k, v in data[kind].items() if v > now}
        return data

    def save(self, data: dict) -> None:
        for kind in ("access", "refresh"):
            data[kind] = dict(sorted(data[kind].items(), key=lambda i: i[1])[-MAX_TOKENS:])
        temporary = self.store.with_suffix(".tmp")
        temporary.write_text(json.dumps(data), encoding="utf-8")
        temporary.chmod(0o600)
        os.replace(temporary, self.store)

    def allows(self, authorization: bytes) -> bool:
        scheme, _, value = authorization.decode("latin-1").partition(" ")
        return scheme.lower() == "bearer" and bool(value) and digest(value) in self.load()["access"]

    def challenge(self) -> bytes:
        """WWW-Authenticate value that tells an agent where to sign in."""
        return f'Bearer resource_metadata="{self.issuer}/.well-known/oauth-protected-resource/mcp"'.encode()

    # ----- HTTP -----

    async def handle(self, scope, receive, send) -> bool:
        """Answer the OAuth routes. False means the request is for something else."""
        path, method = scope["path"], scope["method"]
        if path.startswith("/.well-known/"):
            name = path.removeprefix("/.well-known/").removesuffix("/mcp")
            if name == "oauth-protected-resource":
                await respond(send, 200, self.resource_metadata())
            elif name in ("oauth-authorization-server", "openid-configuration"):
                await respond(send, 200, self.server_metadata())
            else:
                await respond(send, 404, {"error": "not_found"})
        elif path == "/authorize" and method in ("GET", "POST"):
            if method == "GET":
                await self.authorize(send, parameters(scope.get("query_string", b"")), approve=False)
            else:
                await self.authorize(send, parameters(await body(receive)), approve=True)
        elif path == "/token" and method == "POST":
            await self.exchange(send, dict(scope["headers"]), parameters(await body(receive)))
        else:
            return False
        return True

    def resource_metadata(self) -> dict:
        return {"resource": f"{self.issuer}/mcp", "authorization_servers": [self.issuer],
                "bearer_methods_supported": ["header"]}

    def server_metadata(self) -> dict:
        return {
            "issuer": self.issuer,
            "authorization_endpoint": f"{self.issuer}/authorize",
            "token_endpoint": f"{self.issuer}/token",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["client_secret_post", "client_secret_basic"],
            "authorization_response_iss_parameter_supported": True,
        }

    async def authorize(self, send, params: dict, approve: bool) -> None:
        redirect = params.get("redirect_uri", "")
        problem = None
        if params.get("client_id") != CLIENT_ID:
            problem = f"Unknown client ID. Set the agent's OAuth client ID to: {CLIENT_ID}"
        elif not redirect_allowed(redirect):
            problem = "The redirect address is missing or not allowed."
        elif params.get("response_type") != "code":
            problem = "Only response_type=code is supported."
        elif params.get("code_challenge_method") != "S256" or not params.get("code_challenge"):
            problem = "The agent must use PKCE with S256."
        if problem:
            return await page(send, 400, f"<p>{html.escape(problem)}</p>")

        if not approve:
            return await self.consent(send, params)
        if params.get("action") == "deny":
            return await self.back(send, params, {"error": "access_denied"})
        if not same(params.get("access_token", "").strip(), self.token):
            log.warning("OAuth: wrong access token on the approval page")
            return await self.consent(send, params, "That token is not right.")
        now = time.time()
        self.codes = {k: v for k, v in self.codes.items() if v[2] > now}
        code = secrets.token_urlsafe(32)
        self.codes[code] = (redirect, params["code_challenge"], now + CODE_SECONDS)
        log.info("OAuth: connection approved for %s", urlsplit(redirect).netloc)
        await self.back(send, params, {"code": code})

    async def consent(self, send, params: dict, message: str = "") -> None:
        keep = ("client_id", "redirect_uri", "response_type", "code_challenge",
                "code_challenge_method", "state")
        hidden = "".join(f'<input type="hidden" name="{k}" value="{html.escape(params[k])}">'
                         for k in keep if k in params)
        target = urlsplit(params["redirect_uri"])
        warning = f'<p class="bad">{html.escape(message)}</p>' if message else ""
        await page(send, 401 if message else 200, f"""
<p>An agent wants to use your project: it can read and change files and run commands.</p>
<p>After approval you are sent to <b>{html.escape(target.netloc or target.scheme)}</b>.
Continue only if you just started connecting that agent.</p>
{warning}
<form method="post" action="/authorize">{hidden}
<label>Access token (run <code>remotecode token</code>)
<input type="password" name="access_token" autocomplete="off" autofocus></label>
<button name="action" value="allow">Allow</button>
<button name="action" value="deny" class="plain">Deny</button>
</form>""")

    async def back(self, send, params: dict, result: dict) -> None:
        redirect = params["redirect_uri"]
        if "state" in params:
            result["state"] = params["state"]
        result["iss"] = self.issuer
        location = redirect + ("&" if urlsplit(redirect).query else "?") + urlencode(result)
        await send({"type": "http.response.start", "status": 302,
                    "headers": [(b"location", location.encode()), (b"cache-control", b"no-store")]})
        await send({"type": "http.response.body", "body": b""})

    async def exchange(self, send, headers: dict, params: dict) -> None:
        client, secret = params.get("client_id", ""), params.get("client_secret", "")
        scheme, _, value = headers.get(b"authorization", b"").decode("latin-1").partition(" ")
        if scheme.lower() == "basic":
            try:
                user, _, password = base64.b64decode(value, validate=True).decode().partition(":")
                client, secret = unquote_plus(user), unquote_plus(password)
            except ValueError:
                client = secret = ""
        if client != CLIENT_ID or not same(secret, self.secret):
            log.warning("OAuth: wrong client ID or secret")
            return await respond(send, 401, {"error": "invalid_client"})

        grant = params.get("grant_type")
        data = self.load()
        now = time.time()
        if grant == "authorization_code":
            saved = self.codes.pop(params.get("code", ""), None)  # one use only
            proof = hashlib.sha256(params.get("code_verifier", "").encode()).digest()
            challenge = base64.urlsafe_b64encode(proof).decode().rstrip("=")
            if (not saved or saved[2] < now or saved[0] != params.get("redirect_uri")
                    or not same(saved[1], challenge)):
                return await respond(send, 400, {"error": "invalid_grant"})
            refresh = secrets.token_urlsafe(32)
        elif grant == "refresh_token":
            refresh = params.get("refresh_token", "")
            if digest(refresh) not in data["refresh"]:
                return await respond(send, 400, {"error": "invalid_grant"})
        else:
            return await respond(send, 400, {"error": "unsupported_grant_type"})

        access = secrets.token_urlsafe(32)
        data["access"][digest(access)] = now + ACCESS_SECONDS
        data["refresh"][digest(refresh)] = now + REFRESH_SECONDS
        self.save(data)
        await respond(send, 200, {"access_token": access, "token_type": "Bearer",
                                  "expires_in": ACCESS_SECONDS, "refresh_token": refresh})


def parameters(raw: bytes) -> dict:
    return dict(parse_qsl(raw.decode("utf-8", errors="replace"), keep_blank_values=True))


async def body(receive) -> bytes:
    data = b""
    while True:
        message = await receive()
        data += message.get("body", b"")
        if len(data) > MAX_BODY:
            return b""
        if not message.get("more_body"):
            return data


async def respond(send, status: int, payload: dict) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"cache-control", b"no-store")]})
    await send({"type": "http.response.body", "body": json.dumps(payload).encode()})


async def page(send, status: int, content: str) -> None:
    text = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>remotecode_mcp</title>
<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:26rem;margin:3rem auto;padding:0 1rem}}
input[type=password]{{display:block;width:100%;box-sizing:border-box;padding:.6rem;margin:.3rem 0 1rem}}
button{{padding:.6rem 1.4rem;margin-right:.5rem;border:0;border-radius:6px;background:#2563eb;color:#fff}}
button.plain{{background:#6b7280}}.bad{{color:#b91c1c}}</style>
<h1>remotecode_mcp</h1>{content}</html>"""
    csp = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'"
    await send({"type": "http.response.start", "status": status, "headers": [
        (b"content-type", b"text/html; charset=utf-8"), (b"cache-control", b"no-store"),
        (b"content-security-policy", csp.encode()), (b"x-frame-options", b"DENY")]})
    await send({"type": "http.response.body", "body": text.encode()})
