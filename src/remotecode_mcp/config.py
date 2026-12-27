"""Project settings (.remotecode.json) and per-project state."""
import fnmatch
import hashlib
import json
import os
import secrets
import shutil
from pathlib import Path
from urllib.parse import urlsplit

CONFIG_NAME = ".remotecode.json"
OLD_CONFIG_NAMES = (".tether.json", ".projectmcp.json")  # the app's earlier names

DEFAULTS = {
    "exclude": [
        ".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache",
        "dist", "build", "*.egg-info", ".ruff_cache", ".env", ".env.*", "*.pem", "*.key",
    ],
    "keep": [".env.example"],
    "sandbox": {
        "image": "python:3.12-slim",
        "apt": ["git", "ripgrep"],
        "setup": [],
        "ports": [],
        "memory": "4g",
        "cpus": "2",
    },
    "port": None,
    "allowed_hosts": [],
    "allowed_origins": [],
    "public_url": None,
}


class ConfigError(Exception):
    pass


def check(cfg: dict, user: dict) -> None:
    """Fail loudly: a mistyped setting must never silently weaken the sandbox."""
    def need(ok: bool, message: str) -> None:
        if not ok:
            raise ConfigError(f"{CONFIG_NAME}: {message}")

    def strings(value) -> bool:
        return isinstance(value, list) and all(isinstance(v, str) for v in value)

    def valid_port(value) -> bool:
        return type(value) is int and 0 < value < 65536

    unknown = set(user) - set(DEFAULTS)
    need(not unknown, f"unknown setting(s): {', '.join(sorted(unknown))}")
    unknown = set(cfg["sandbox"]) - set(DEFAULTS["sandbox"])
    need(not unknown, f"unknown sandbox setting(s): {', '.join(sorted(unknown))}")
    for key in ("exclude", "keep", "allowed_hosts", "allowed_origins"):
        need(strings(cfg[key]), f"'{key}' must be a list of text values")
    box = cfg["sandbox"]
    for key in ("apt", "setup"):
        need(strings(box[key]), f"'sandbox.{key}' must be a list of text values")
    need(isinstance(box["ports"], list) and all(map(valid_port, box["ports"])),
         "'sandbox.ports' must be a list of port numbers")
    need(cfg["port"] is None or valid_port(cfg["port"]), "'port' must be a port number or null")
    need(cfg["public_url"] is None or isinstance(cfg["public_url"], str), "'public_url' must be text or null")


def config_path(root: Path) -> Path:
    found = next((root / n for n in (CONFIG_NAME, *OLD_CONFIG_NAMES) if (root / n).exists()), None)
    return found or root / CONFIG_NAME


def load(root: Path) -> dict:
    cfg = json.loads(json.dumps(DEFAULTS))
    path = config_path(root)
    if path.exists():
        try:
            user = json.loads(path.read_text(encoding="utf-8-sig"))
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            raise ConfigError(f"{CONFIG_NAME} is not valid JSON: {e}") from e
        if not isinstance(user, dict) or not isinstance(user.get("sandbox", {}), dict):
            raise ConfigError(f"{CONFIG_NAME}: the file and 'sandbox' must be JSON objects")
        cfg["sandbox"].update(user.pop("sandbox", {}))
        cfg.update(user)
        check(cfg, user)
    return cfg


def starter(root: Path) -> dict:
    """A first config, with setup commands guessed from the project files."""
    cfg = json.loads(json.dumps(DEFAULTS))
    box = cfg["sandbox"]
    if (root / "requirements.txt").exists():
        box["setup"].append("pip install -r requirements.txt")
    elif (root / "pyproject.toml").exists():
        box["setup"].append("pip install -e .")
    if (root / "package.json").exists():
        box["apt"] += ["nodejs", "npm"]
        box["setup"].append("npm install")
    return cfg


def excluded(rel: str, cfg: dict) -> bool:
    """True if a relative path (with / separators) is left out of the sandbox."""
    parts = rel.split("/")
    for i, part in enumerate(parts):
        prefix = "/".join(parts[: i + 1])
        if any(fnmatch.fnmatch(part, k) or fnmatch.fnmatch(prefix, k) for k in cfg["keep"]):
            continue
        if any(fnmatch.fnmatch(part, x) or fnmatch.fnmatch(prefix, x) for x in cfg["exclude"]):
            return True
    return False


def project_id(root: Path) -> str:
    return hashlib.sha256(os.path.normcase(str(root)).encode()).hexdigest()[:12]


def base_dir() -> Path:
    if "REMOTECODE_HOME" in os.environ:
        return Path(os.environ["REMOTECODE_HOME"])
    new = Path.home() / ".remotecode"
    for name in (".tether", ".projectmcp"):  # keep tokens, baselines and backups after a rename
        old = Path.home() / name
        if old.is_dir() and not new.exists():
            shutil.copytree(old, new, ignore=shutil.ignore_patterns("running.json", "stop"))
    return new


def state_dir(root: Path) -> Path:
    path = base_dir() / project_id(root)
    path.mkdir(parents=True, exist_ok=True)
    return path


def token(root: Path) -> str:
    path = state_dir(root) / "token"
    if not path.exists():
        path.write_text(secrets.token_urlsafe(32), encoding="utf-8")
        path.chmod(0o600)
    return path.read_text(encoding="utf-8").strip()


def token_in_use(root: Path) -> str:
    """A resumed sandbox keeps the token it was created with."""
    path = state_dir(root) / "token-in-use"
    return path.read_text(encoding="utf-8").strip() if path.exists() else token(root)


def rotate_token(root: Path) -> str:
    (state_dir(root) / "token").unlink(missing_ok=True)
    return token(root)


def clean_public_url(url: str) -> str:
    """https://host[:port], the address remote agents use. A trailing /mcp is dropped."""
    text = url.strip().rstrip("/").removesuffix("/mcp")
    parts = urlsplit(text)
    local_http = parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1")
    secure = parts.scheme == "https" or local_http
    if (not secure or not parts.hostname or "@" in parts.netloc or parts.path or parts.query
            or parts.fragment or any(c <= " " or c in '"<>\\' for c in text)):
        raise ConfigError(f"Public URL must look like https://name.ngrok-free.app, not {url!r}")
    return f"{parts.scheme}://{parts.netloc.lower()}"


def public_url(root: Path, cfg: dict, given: str | None = None) -> str | None:
    """--public-url is remembered for this project; "off" forgets it. OAuth is on when set."""
    saved = state_dir(root) / "public-url"
    if given == "off":
        saved.unlink(missing_ok=True)
        return None
    if given:
        url = clean_public_url(given)
        saved.write_text(url, encoding="utf-8")
        return url
    if cfg["public_url"]:
        return clean_public_url(cfg["public_url"])
    return saved.read_text(encoding="utf-8").strip() if saved.exists() else None


def port(root: Path, cfg: dict) -> int:
    """Stable per project, so a saved client config keeps working."""
    return int(cfg["port"] or 8700 + int(project_id(root), 16) % 200)
