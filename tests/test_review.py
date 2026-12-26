import json
from pathlib import Path

import pytest

from remotecode_mcp import config, review, sandbox


@pytest.fixture
def box(project, monkeypatch):
    """A pretend container: a dict of files, and a record of docker commands."""
    files, calls = {"app.py": b"print('v2')\n", "new.py": b"new\n"}, []
    config.state_dir(project)
    sandbox.save_baseline(project, {"app.py": sandbox.digest(b"print('v1')\n")})
    monkeypatch.setattr(sandbox, "sandbox_files", lambda root, cfg: (dict(files), set()))

    def docker(*args, **kwargs):
        calls.append((args, kwargs.get("input")))
        return type("Result", (), {"stdout": b"true\n"})()

    monkeypatch.setattr(sandbox, "docker", docker)
    return files, calls


def request(items, path):
    return next(f"{i['hash']}:{i['path']}" for i in items if i["path"] == path)


def test_export_gives_two_files_to_compare(project, box):
    items = review.export(project, config.load(project))
    by_path = {i["path"]: i for i in items}
    assert Path(by_path["app.py"]["left"]) == project / "app.py"
    assert Path(by_path["app.py"]["right"]).read_bytes() == b"print('v2')\n"
    assert Path(by_path["new.py"]["left"]).read_bytes() == b""
    json.dumps(items)


def test_accept_only_the_chosen_file(project, box):
    cfg = config.load(project)
    review.accept(project, cfg, [request(review.export(project, cfg), "new.py")])
    assert (project / "new.py").read_bytes() == b"new\n"
    assert (project / "app.py").read_bytes() == b"print('v1')\n"


def test_accept_refuses_a_file_that_changed_after_review(project, box):
    files, _ = box
    cfg = config.load(project)
    wanted = request(review.export(project, cfg), "app.py")
    files["app.py"] = b"something sneaky\n"
    with pytest.raises(sandbox.SandboxError, match="changed since"):
        review.accept(project, cfg, [wanted])
    assert (project / "app.py").read_bytes() == b"print('v1')\n"


def test_reject_puts_your_version_back(project, box):
    _, calls = box
    cfg = config.load(project)
    items = review.export(project, cfg)
    review.reject(project, cfg, [request(items, "app.py"), request(items, "new.py")])
    assert any(data == b"print('v1')\n" and args[-1] == "/workspace/app.py" for args, data in calls)
    assert any(args[2:] == ("rm", "-f", "--", "/workspace/new.py") for args, _ in calls)
    assert (project / "app.py").read_bytes() == b"print('v1')\n"
