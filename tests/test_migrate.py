import shutil
import stat
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from firestation_gateway import config, core, migrate

V1_FILE = Path(__file__).parent / "data" / "config_v1.yaml"


@pytest.fixture
def v1_file(tmp_path):
    path = tmp_path / "config.yaml"
    shutil.copy(V1_FILE, path)
    return path


def _route_tuples(cfg):
    return [(r.producer, r.event, r.actions) for r in cfg.routes]


def test_migrate_v1(v1_file):
    before = config.load(v1_file)
    original = v1_file.read_text(encoding="utf-8")

    messages = migrate.migrate(v1_file)

    after = config.load(v1_file)
    assert after.version == 2
    assert _route_tuples(after) == _route_tuples(before)
    assert [s.params for s in after.consumers] == [
        s.params for s in before.consumers
    ]

    # tokens moved to the secrets file
    text = v1_file.read_text(encoding="utf-8")
    assert "token: !secret tetracontrol_token" in text
    assert "token: !secret connect_token" in text
    assert "XYZ" not in text
    secrets_file = v1_file.parent / "secrets.yaml"
    assert yaml.safe_load(secrets_file.read_text(encoding="utf-8")) == {
        "tetracontrol_token": "XYZ",
        "connect_token": "ABC",
    }
    assert stat.S_IMODE(secrets_file.stat().st_mode) == 0o600
    assert not after.warnings

    # backup of the original file
    [backup] = v1_file.parent.glob("config.yaml.*.bak")
    assert backup.read_text(encoding="utf-8") == original
    assert any(str(backup) in m for m in messages)


def test_migrate_twice(v1_file):
    migrate.migrate(v1_file)
    messages = migrate.migrate(v1_file)
    assert messages == [f"{v1_file}: already version 2"]
    assert len(list(v1_file.parent.glob("*.bak"))) == 1


def test_migrate_invalid_config_is_not_changed(v1_file):
    text = v1_file.read_text(encoding="utf-8")
    text = text.replace('dest: "0000000"', "dest: 0000000")
    v1_file.write_text(text, encoding="utf-8")

    with pytest.raises(config.ConfigError):
        migrate.migrate(v1_file)

    assert v1_file.read_text(encoding="utf-8") == text
    assert not list(v1_file.parent.glob("*.bak"))
    assert not (v1_file.parent / "secrets.yaml").exists()


def test_migrate_keeps_existing_secrets(v1_file):
    secrets_file = v1_file.parent / "secrets.yaml"
    secrets_file.write_text(
        "tetracontrol_token: OTHER\nconnect_token: ABC\n", encoding="utf-8"
    )
    secrets_file.chmod(0o600)

    migrate.migrate(v1_file)

    secrets = yaml.safe_load(secrets_file.read_text(encoding="utf-8"))
    assert secrets == {
        "tetracontrol_token": "OTHER",
        "connect_token": "ABC",
        "tetracontrol_token_2": "XYZ",
    }
    cfg = config.load(v1_file)
    tokens = [s.params.token.get_secret_value() for s in cfg.consumers]
    assert tokens == ["XYZ", "ABC"]


def test_cli_migrate(v1_file):
    runner = CliRunner()
    result = runner.invoke(
        core.main, ["--migrate-config", "--config", str(v1_file)]
    )
    assert result.exit_code == 0
    assert "converted to version 2" in result.output

    result = runner.invoke(
        core.main, ["--check-config", "--config", str(v1_file)]
    )
    assert result.exit_code == 0
