import json

import pytest

from remotecode_mcp import config


def write(project, data):
    (project / config.CONFIG_NAME).write_text(json.dumps(data), encoding="utf-8")


def test_secrets_and_modules_are_excluded_by_default(project):
    cfg = config.load(project)
    for path in [".env", "a/.env.local", "node_modules/x.js", "certs/server.key", "src/a.egg-info/PKG"]:
        assert config.excluded(path, cfg), path
    for path in ["app.py", ".env.example", "src/environment.py"]:
        assert not config.excluded(path, cfg), path


@pytest.mark.parametrize("bad", [
    {"exclude": ".env"}, {"excludes": []}, {"sandbox": {"setpu": []}},
    {"sandbox": {"ports": ["80"]}}, {"port": 70000}, {"sandbox": []}, [],
])
def test_mistyped_settings_are_rejected(project, bad):
    write(project, bad)
    with pytest.raises(config.ConfigError):
        config.load(project)


def test_invalid_json_is_a_clear_error(project):
    (project / config.CONFIG_NAME).write_text("{", encoding="utf-8")
    with pytest.raises(config.ConfigError, match="not valid JSON"):
        config.load(project)


def test_starter_config_loads(project):
    (project / "requirements.txt").write_text("")
    write(project, config.starter(project))
    assert config.load(project)["sandbox"]["setup"] == ["pip install -r requirements.txt"]


def test_token_is_stable_until_rotated(project):
    first = config.token(project)
    assert config.token(project) == first
    assert config.rotate_token(project) != first
