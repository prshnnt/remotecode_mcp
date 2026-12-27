"""Safe mode: the same server, running inside Docker on a copy of the project."""
import difflib
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from rich.prompt import Prompt

from . import config, ui
from .instances import Tracker
from .serve import announce, watch_parent

# Files that could make your own computer run something: never copied back.
PROTECTED = {
    ".git", ".vscode", ".devcontainer", ".claude", ".mcp.json", ".husky", ".envrc", ".idea", ".vs",
    config.CONFIG_NAME, *config.OLD_CONFIG_NAMES,
}


class SandboxError(Exception):
    pass


def docker(*args: str, check: bool = True, **kwargs) -> subprocess.CompletedProcess:
    kwargs.setdefault("capture_output", True)
    if "input" not in kwargs:
        kwargs.setdefault("stdin", subprocess.DEVNULL)
    result = subprocess.run(["docker", *args], check=False, **kwargs)
    if check and result.returncode:
        detail = (result.stderr or b"").decode(errors="replace").strip()
        raise SandboxError(f"docker {args[0]} failed. {detail}")
    return result


def require_docker() -> None:
    if not shutil.which("docker"):
        raise SandboxError("Docker is not installed. Install Docker Desktop for safe mode.")
    if docker("info", check=False).returncode:
        raise SandboxError("Docker is not running. Start Docker Desktop and try again.")


def name_of(root: Path) -> str:
    return f"remotecode-{config.project_id(root)}"


def exists(root: Path) -> bool:
    return docker("container", "inspect", name_of(root), check=False).returncode == 0


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def project_files(root: Path, cfg: dict):
    """(relative path, absolute path) for every file that goes into the sandbox."""
    for base, dirs, files in os.walk(root):
        here = Path(base)
        def wanted(n, here=here):
            p = here / n
            return not p.is_symlink() and not config.excluded(p.relative_to(root).as_posix(), cfg)
        dirs[:] = [d for d in dirs if wanted(d)]
        for n in files:
            if wanted(n):
                yield (here / n).relative_to(root).as_posix(), here / n


def dockerfile(cfg: dict) -> str:
    box = cfg["sandbox"]
    image = box["image"]
    if not re.fullmatch(r"[\w./:@-]+", image):
        raise SandboxError(f"Invalid image name: {image!r}")
    lines = [f"FROM {image}"]
    if box["apt"]:
        packages = " ".join(shlex.quote(p) for p in box["apt"])
        lines.append("RUN apt-get update && apt-get install -y --no-install-recommends "
                     f"ca-certificates {packages} && rm -rf /var/lib/apt/lists/*")
    lines += [
        'RUN python3 -m venv /opt/mcp && /opt/mcp/bin/pip install --no-cache-dir "mcp>=2,<3" uvicorn rich '
        "&& python3 -m venv /opt/venv && useradd -m agent",
        "ENV PATH=/opt/venv/bin:$PATH VIRTUAL_ENV=/opt/venv",
        "COPY app /opt/app",
        'RUN /opt/mcp/bin/python -c "import site; '
        "open(site.getsitepackages()[0] + '/app.pth', 'w').write('/opt/app')\"",
        "COPY workspace /workspace",
        "WORKDIR /workspace",
    ]
    # A baseline commit lets the agent use git diff to see its own changes.
    ignore = " ".join(shlex.quote(x) for x in cfg["exclude"])
    script = ("command -v git >/dev/null || exit 0; "
              f"git init -q && printf '%s\\n' {ignore} >> .git/info/exclude && git add -A && "
              "git -c user.name=sandbox -c user.email=sandbox@local commit -qm baseline --allow-empty")
    lines.append("RUN " + json.dumps(["bash", "-c", script]))
    lines += ["RUN " + json.dumps(["bash", "-c", cmd]) for cmd in box["setup"]]
    lines += ["RUN chown -R agent:agent /workspace /opt/venv", "USER agent"]
    return "\n".join(lines) + "\n"


def create(root: Path, cfg: dict, port: int, token: str, log) -> None:
    name = name_of(root)
    box = cfg["sandbox"]
    with tempfile.TemporaryDirectory() as tmp:
        context = Path(tmp)
        (context / "workspace").mkdir()
        baseline = {}
        for rel, source in project_files(root, cfg):
            target = context / "workspace" / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            data = source.read_bytes()
            target.write_bytes(data)
            if os.name != "nt":
                shutil.copymode(source, target)
            baseline[rel] = digest(data)
        shutil.copytree(Path(__file__).parent, context / "app" / "remotecode_mcp",
                        ignore=shutil.ignore_patterns("__pycache__"))
        (context / "Dockerfile").write_text(dockerfile(cfg), encoding="utf-8", newline="\n")
        log(f"Copied {len(baseline)} files. Building the sandbox image (first time is slow)...")
        extra = shlex.split(os.environ.get("REMOTECODE_BUILD_FLAGS", ""))
        docker("build", *extra, "-t", name, str(context), capture_output=False, stdout=sys.stderr)

    publish = ["-p", f"127.0.0.1:{port}:{port}"]
    for p in box["ports"]:
        publish += ["-p", f"127.0.0.1:{int(p)}:{int(p)}"]
    docker(
        "create", "--name", name, "--init",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--pids-limit", "512", "--memory", str(box["memory"]), "--cpus", str(box["cpus"]),
        *publish, "-e", "REMOTECODE_TOKEN", "-e", "REMOTECODE_ORIGINS", "-e", "REMOTECODE_PUBLIC_URL", name,
        "/opt/mcp/bin/python", "-m", "remotecode_mcp", "internal", "/workspace", str(port),
        env={**os.environ, "REMOTECODE_TOKEN": token,
             "REMOTECODE_ORIGINS": json.dumps(cfg["allowed_origins"]),
             "REMOTECODE_PUBLIC_URL": cfg["public_url"] or ""},
    )
    (config.state_dir(root) / "baseline.json").write_text(json.dumps(baseline), encoding="utf-8")


def load_baseline(root: Path) -> dict:
    path = config.state_dir(root) / "baseline.json"
    if not path.exists():
        raise SandboxError("No sandbox has been created for this folder.")
    return json.loads(path.read_text(encoding="utf-8"))


def save_baseline(root: Path, baseline: dict) -> None:
    (config.state_dir(root) / "baseline.json").write_text(json.dumps(baseline), encoding="utf-8")


def safe_name(rel: str) -> bool:
    """Reject names that Windows would treat as a different or outside path."""
    return all(
        p not in ("", ".", "..") and not p.endswith((".", " "))
        and not re.search(r"[\\:]|~\d", p)
        for p in rel.split("/")
    )


def sandbox_files(root: Path, cfg: dict) -> tuple[dict, set]:
    """Read regular files out of the container without unpacking anything to disk."""
    proc = subprocess.Popen(["docker", "cp", f"{name_of(root)}:/workspace/.", "-"],
                            stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
    files, skipped = {}, set()  # skipped: present, but links or unsafe names
    with tarfile.open(fileobj=proc.stdout, mode="r|") as tar:
        for member in tar:
            rel = member.name.removeprefix("./")
            if member.isdir() or config.excluded(rel, cfg):
                continue
            if member.isfile() and safe_name(rel):
                files[rel] = tar.extractfile(member).read()
            else:
                skipped.add(rel)
    proc.stdout.close()
    if proc.wait():
        raise SandboxError("Could not read files from the sandbox.")
    return files, skipped


def changes(root: Path, cfg: dict):
    """(kind, path, new bytes or None, note) for everything the agent changed."""
    baseline = load_baseline(root)
    now, skipped = sandbox_files(root, cfg)
    result = []
    for rel in sorted(set(baseline) | set(now)):
        if rel in skipped or config.excluded(rel, cfg):
            continue  # not the same as deleted
        data = now.get(rel)
        new_hash = digest(data) if data is not None else None
        if new_hash == baseline.get(rel):
            continue
        kind = "D" if data is None else "A" if rel not in baseline else "M"
        target = root / rel
        host_hash = digest(target.read_bytes()) if target.is_file() else None
        note = ""
        if any(p.lower() in PROTECTED for p in rel.split("/")):
            note = "blocked: protected file"
        elif not target.resolve().is_relative_to(root) or target.is_symlink():
            note = "blocked: link or outside the project"
        elif target.is_dir() or any(p.is_file() for p in target.parents if p.is_relative_to(root)):
            note = "blocked: a file and a folder have the same name"
        elif host_hash == new_hash:
            continue
        elif host_hash != baseline.get(rel):
            note = "conflict: you also changed this file"
        result.append((kind, rel, data, note))
    return result


def show_diff(root: Path, items) -> None:
    for _, rel, data, _ in items:
        target = root / rel
        try:
            old = target.read_bytes().decode() if target.is_file() else ""
            new = data.decode() if data is not None else ""
        except UnicodeDecodeError:
            ui.warn(f"--- {rel}: binary file")
            continue
        for line in difflib.unified_diff(old.splitlines(), new.splitlines(),
                                         f"yours/{rel}", f"sandbox/{rel}", lineterm=""):
            ui.diff_line(line)


def pull(root: Path, cfg: dict, assume_yes: bool = False) -> None:
    require_docker()
    items = changes(root, cfg)
    if not items:
        ui.ok("No changes to bring back.")
        return
    ui.changes_table(items)
    ready = [i for i in items if not i[3]]
    if not ready:
        ui.warn("Nothing can be applied automatically.")
        return
    if not assume_yes:
        ui.say("y = apply   n = cancel   d = diff here   v = diff in VS Code", "dim")
        while True:
            answer = Prompt.ask(f"Apply {len(ready)} change(s) to your real files?",
                                choices=["y", "n", "d", "v"], default="n", console=ui.out)
            if answer == "d":
                show_diff(root, ready)
                continue
            if answer == "v":
                from . import review  # imported here: review builds on this module
                wanted = {i[1] for i in ready}
                review.open_in_code(root, [x for x in review.export(root, cfg) if x["path"] in wanted])
                continue
            if answer != "y":
                ui.warn("Nothing changed.")
                return
            break
    backup = apply(root, ready)
    ui.ok(f"Applied {len(ready)} change(s).")
    if backup:
        ui.say(f"Your previous versions are saved in {backup}", "dim")


def apply(root: Path, items) -> Path | None:
    """Write the changes, keeping a copy of every file that is replaced or deleted."""
    baseline = load_baseline(root)
    stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1_000_000:06d}"
    backup = config.state_dir(root) / "backups" / stamp
    saved = False
    try:
        for _, rel, data, _ in items:
            target = root / rel
            if target.is_file():
                (backup / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, backup / rel)
                saved = True
            if data is None:
                target.unlink(missing_ok=True)
                baseline.pop(rel, None)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                baseline[rel] = digest(data)
    finally:  # record what was applied, even if a later file failed
        save_baseline(root, baseline)
    return backup if saved else None


def container_settings(name: str) -> tuple[int, str, str | None]:
    """The port, token and public URL an existing container was created with."""
    found = docker("container", "inspect", "-f", "{{json .Config}}", name)
    data = json.loads(found.stdout)
    env = dict(item.split("=", 1) for item in data["Env"])
    return int(data["Cmd"][-1]), env["REMOTECODE_TOKEN"], env.get("REMOTECODE_PUBLIC_URL") or None


def wait_until_up(port: int, proc) -> bool:
    for _ in range(300):
        if proc.poll() is not None:
            return False
        try:
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                f"http://127.0.0.1:{port}/mcp", timeout=1)
        except urllib.error.HTTPError:
            return True  # 401: the server is answering
        except OSError:
            time.sleep(0.2)
    return False


def run(root: Path, cfg: dict, port: int, fresh: bool, discard: bool,
        output: str, parent_pipe: bool) -> None:
    require_docker()

    def log(text):
        print(text, file=sys.stderr, flush=True)

    name = name_of(root)
    if exists(root) and fresh:
        if not discard and any(not c[3].startswith("blocked") for c in changes(root, cfg)):
            raise SandboxError("The sandbox has changes you haven't pulled. Run 'remotecode pull', "
                               "or add --discard to throw them away.")
        docker("rm", "-f", name)
    token = config.token(root)
    public_url = cfg["public_url"]
    if exists(root):
        log("Resuming the existing sandbox. It does NOT include edits you made since it was "
            "created; use --fresh to copy the project again.")
        wanted = port
        port, current, address = container_settings(name)
        if address != public_url:
            log("The public URL changed since this sandbox was created; use --fresh to apply it.")
            public_url = address
        if port != wanted:
            log(f"This sandbox was created on port {port}; use --fresh to move it to {wanted}.")
        if current != token:
            log("The token changed since this sandbox was created; use --fresh to apply the new one.")
            token = current
    else:
        create(root, cfg, port, token, log)

    proc = subprocess.Popen(["docker", "start", "--attach", name],
                            stdin=subprocess.DEVNULL, stdout=sys.stderr)

    def stop():
        docker("stop", "-t", "3", name, check=False)

    if parent_pipe:
        watch_parent(stop)
    tracker = None
    try:
        if not wait_until_up(port, proc):
            raise SandboxError(f"The sandbox did not start. See: docker logs {name}")
        (config.state_dir(root) / "token-in-use").write_text(token, encoding="utf-8")
        tracker = Tracker(root, port, "safe", stop)
        announce("safe", port, token, output, public_url)
        while proc.poll() is None:
            time.sleep(0.5)
    finally:
        stop()
        if tracker:
            tracker.close()
