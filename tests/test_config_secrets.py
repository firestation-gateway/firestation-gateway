import os

import pytest
from click.testing import CliRunner

from firestation_gateway import config, core

CONFIG = """
version: 2
producers:
  - {name: RWM, type: genius, params: {line: -1}}
consumers:
  - name: Tetracontrol
    type: tetracontrol
    params:
      url: "http://test"
      token: !secret tetracontrol_token
      testmode: true
routes: []
"""


@pytest.fixture
def config_file(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(CONFIG, encoding="utf-8")
    return path


def _write_secrets(path, text, mode=0o600):
    path.write_text(text, encoding="utf-8")
    os.chmod(path, mode)
    return path


def _token(cfg):
    return cfg.consumers[0].params.token.get_secret_value()


def test_secret_from_default_file(config_file):
    _write_secrets(
        config_file.parent / "secrets.yaml", "tetracontrol_token: S3CRET\n"
    )
    cfg = config.load(config_file)
    assert _token(cfg) == "S3CRET"
    assert not cfg.warnings


def test_secret_from_given_file(config_file, tmp_path):
    other = _write_secrets(tmp_path / "other.yaml", "tetracontrol_token: X\n")
    cfg = config.load(config_file, other)
    assert _token(cfg) == "X"


def test_missing_secrets_file(config_file):
    with pytest.raises(config.ConfigError) as exc:
        config.load(config_file)
    assert exc.value.errors == [
        "config.consumers.0.params.token: secret 'tetracontrol_token' not "
        f"found (secrets file '{config_file.parent / 'secrets.yaml'}' "
        "does not exist)"
    ]


def test_missing_given_secrets_file(config_file, tmp_path):
    with pytest.raises(config.ConfigError, match="No such file"):
        config.load(config_file, tmp_path / "missing.yaml")


def test_missing_secret(config_file):
    _write_secrets(config_file.parent / "secrets.yaml", "other: X\n")
    with pytest.raises(config.ConfigError, match="'tetracontrol_token' not"):
        config.load(config_file)


def test_invalid_secrets_file(config_file):
    _write_secrets(config_file.parent / "secrets.yaml", "- a\n- b\n")
    with pytest.raises(config.ConfigError, match="'name: value' entries"):
        config.load(config_file)


def test_warning_if_secrets_readable_by_others(config_file):
    _write_secrets(
        config_file.parent / "secrets.yaml",
        "tetracontrol_token: S3CRET\n",
        mode=0o644,
    )
    cfg = config.load(config_file)
    assert len(cfg.warnings) == 1
    assert "chmod 600" in cfg.warnings[0]


def test_secret_value_not_in_check_output(config_file):
    _write_secrets(
        config_file.parent / "secrets.yaml", "tetracontrol_token: S3CRET\n"
    )
    result = CliRunner().invoke(
        core.main, ["--check-config", "--config", str(config_file)]
    )
    assert result.exit_code == 0
    assert "S3CRET" not in result.output
