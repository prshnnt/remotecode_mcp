from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def private_state(tmp_path, monkeypatch):
    """Never touch the real ~/.remotecode while testing."""
    monkeypatch.setenv("REMOTECODE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[1] / "src"))


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "app.py").write_bytes(b"print('v1')\n")
    return root.resolve()
