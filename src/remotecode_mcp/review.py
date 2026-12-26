"""Review sandbox changes one by one, for example as diffs in VS Code."""
import shutil
from pathlib import Path

from . import config, sandbox

MISSING = "-"  # the "hash" of a deleted file


def fingerprint(data: bytes | None) -> str:
    return MISSING if data is None else sandbox.digest(data)


def export(root: Path, cfg: dict) -> list[dict]:
    """Write each changed file to a private folder, so an editor can show the diffs."""
    out = config.state_dir(root) / "review"
    shutil.rmtree(out, ignore_errors=True)
    items = []
    for kind, rel, data, note in sandbox.changes(root, cfg):
        right = out / ("deleted" if data is None else "sandbox") / rel
        right.parent.mkdir(parents=True, exist_ok=True)
        right.write_bytes(data or b"")
        left = root / rel
        if not left.is_file() or not left.resolve().is_relative_to(root):
            left = out / "empty" / rel
            left.parent.mkdir(parents=True, exist_ok=True)
            left.write_bytes(b"")
        items.append({"path": rel, "kind": kind, "note": note, "hash": fingerprint(data),
                      "left": str(left), "right": str(right)})
    return items


def select(root: Path, cfg: dict, wanted: list[str]):
    """Match 'hash:path' requests to current changes; refuse anything changed since review."""
    current = {item[1]: item for item in sandbox.changes(root, cfg)}
    chosen = []
    for entry in wanted:
        expected, _, rel = entry.partition(":")
        item = current.get(rel)
        if item is None or fingerprint(item[2]) != expected:
            raise sandbox.SandboxError(f"{rel} changed since you reviewed it. Refresh and look again.")
        if item[3].startswith("blocked"):
            raise sandbox.SandboxError(f"{rel} is {item[3]}")
        chosen.append(item)
    return chosen


def accept(root: Path, cfg: dict, wanted: list[str]) -> None:
    backup = sandbox.apply(root, select(root, cfg, wanted))
    print(f"Accepted {len(wanted)} file(s)." + (f" Backup: {backup}" if backup else ""))


def reject(root: Path, cfg: dict, wanted: list[str]) -> None:
    """Put your version back into the sandbox, so the agent's change is gone."""
    chosen = select(root, cfg, wanted)
    name = sandbox.name_of(root)
    state = sandbox.docker("container", "inspect", "-f", "{{.State.Running}}", name)
    if state.stdout.strip() != b"true":
        raise sandbox.SandboxError("Start safe mode first: rejecting writes into the running sandbox.")
    baseline = sandbox.load_baseline(root)
    for _, rel, _, _ in chosen:
        source, target = root / rel, f"/workspace/{rel}"
        if source.is_file():
            data = source.read_bytes()
            # Runs as the sandbox user, so the agent can still edit the file afterwards.
            sandbox.docker("exec", "-i", name, "sh", "-c", 'mkdir -p "$(dirname "$1")" && cat > "$1"',
                           "sh", target, input=data)
            baseline[rel] = sandbox.digest(data)
        else:
            sandbox.docker("exec", name, "rm", "-f", "--", target)
            baseline.pop(rel, None)
    sandbox.save_baseline(root, baseline)
    print(f"Rejected {len(chosen)} file(s).")


def open_in_code(root: Path, items: list[dict]) -> None:
    """For 'remotecode pull': open each diff in a VS Code window."""
    code = shutil.which("code")
    if not code:
        print("The 'code' command was not found. Use d to see the diff here.")
        return
    for item in items:
        # On Windows 'code' is a batch file, so refuse names the command shell would interpret.
        if any(c in item["left"] + item["right"] for c in '&|<>^%!"'):
            print(f"Not opening {item['path']!r}: unusual characters in its path. Use d instead.")
            continue
        sandbox.subprocess.run([code, "--reuse-window", "--diff", item["left"], item["right"]],
                               check=False, stdin=sandbox.subprocess.DEVNULL)
