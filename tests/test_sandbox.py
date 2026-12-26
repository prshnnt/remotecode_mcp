"""Pull logic, with the container replaced by a dictionary (no Docker needed)."""
import json
import os
import shutil
import subprocess

import pytest

from remotecode_mcp import config, sandbox


def baseline(project, files):
    hashes = {name: sandbox.digest(data) for name, data in files.items()}
    (config.state_dir(project) / "baseline.json").write_text(json.dumps(hashes))


def changes(project, monkeypatch, files, skipped=()):
    monkeypatch.setattr(sandbox, "sandbox_files", lambda root, cfg: (files, set(skipped)))
    return sandbox.changes(project, config.load(project))


def test_changes_are_detected_and_dangerous_ones_blocked(project, monkeypatch):
    baseline(project, {"app.py": b"print('v1')\n", "linked": b"x"})
    (project / "folder").mkdir()
    found = changes(project, monkeypatch, {
        "app.py": b"print('v2')\n", "new.py": b"", "folder": b"clash",
        ".vscode/tasks.json": b"{}", ".husky/pre-commit": b"bad",
    }, skipped=["linked"])
    notes = {rel: (kind, note.split(":")[0]) for kind, rel, _, note in found}
    assert notes == {
        "app.py": ("M", ""), "new.py": ("A", ""), "folder": ("A", "blocked"),
        ".vscode/tasks.json": ("A", "blocked"), ".husky/pre-commit": ("A", "blocked"),
    }


def test_your_own_edits_are_a_conflict(project, monkeypatch):
    baseline(project, {"app.py": b"print('v1')\n"})
    (project / "app.py").write_bytes(b"mine\n")
    found = changes(project, monkeypatch, {"app.py": b"theirs\n"})
    assert found[0][3].startswith("conflict")


def test_apply_keeps_a_backup(project, monkeypatch):
    baseline(project, {"app.py": b"print('v1')\n"})
    found = changes(project, monkeypatch, {"app.py": b"print('v2')\n"})
    backup = sandbox.apply(project, found)
    assert (project / "app.py").read_bytes() == b"print('v2')\n"
    assert (backup / "app.py").read_bytes() == b"print('v1')\n"
    assert changes(project, monkeypatch, {"app.py": b"print('v2')\n"}) == []


@pytest.mark.parametrize("name", ["../x", "a\\b", "C:x", "GIT~1/config", ".git./config"])
def test_unsafe_names(name):
    assert not sandbox.safe_name(name)


def test_dockerfile_quotes_exclude_patterns(project):
    cfg = config.load(project)
    cfg["exclude"].append("100% $(x)")
    text = sandbox.dockerfile(cfg)
    assert "'100% $(x)'" in text


@pytest.mark.skipif(not (shutil.which("bash") and shutil.which("git")) or os.name == "nt",
                    reason="needs bash and git")
def test_baseline_step_writes_one_exclude_per_line(project):
    cfg = config.load(project)
    cfg["exclude"].append("100% $(x)")
    line = next(x for x in sandbox.dockerfile(cfg).splitlines() if "git init" in x)
    subprocess.run(json.loads(line.removeprefix("RUN ")), cwd=project, check=True)
    written = (project / ".git/info/exclude").read_text().splitlines()
    assert written[-1] == "100% $(x)"
    assert ".env" in written
