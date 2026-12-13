import os
import shutil
import signal
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

import firestation_gateway
from firestation_gateway import config, core
from firestation_gateway.web import configstore
from firestation_gateway.web.configstore import ConfigStore, ConflictError

EXAMPLE_FILE = (
    Path(firestation_gateway.__file__).parent / core.CONFIG_EXAMPLE_FILE
)
V1_FILE = Path(__file__).parent / "data" / "config_v1.yaml"


@pytest.fixture
def no_systemd(monkeypatch):
    """systemctl reports no running gateway."""

    def run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, "0\n", "")

    monkeypatch.setattr(configstore.subprocess, "run", run)


@pytest.fixture
def store(tmp_path, no_systemd):
    path = tmp_path / "config.yaml"
    shutil.copy(EXAMPLE_FILE, path)
    return ConfigStore(path)


def test_load(store):
    snapshot = store.load()
    assert snapshot.version == 2
    assert [p["name"] for p in snapshot.raw["producers"]] == ["Input1", "RWM"]
    assert snapshot.secrets == {}


def test_load_v1(tmp_path, no_systemd):
    path = tmp_path / "config.yaml"
    shutil.copy(V1_FILE, path)
    snapshot = ConfigStore(path).load()
    assert snapshot.version == 1
    assert snapshot.raw["version"] == 2
    assert len(snapshot.raw["routes"]) == 3


def test_load_missing_file(tmp_path, no_systemd):
    snapshot = ConfigStore(tmp_path / "config.yaml").load()
    assert snapshot.raw == {
        "version": 2,
        "producers": [],
        "consumers": [],
        "routes": [],
    }


def test_save(store):
    snapshot = store.load()
    snapshot.raw["routes"][0]["description"] = "Geändert"

    message = store.save(snapshot.raw, snapshot.revision)

    assert "Gateway läuft nicht" in message
    saved = config.load(store.config_path)
    assert saved.routes[0].description == "Geändert"
    # backup of the previous file
    [backup] = store.backups()
    assert backup.path.read_text(encoding="utf-8") == EXAMPLE_FILE.read_text(
        encoding="utf-8"
    )
    assert stat.S_IMODE(backup.path.stat().st_mode) == 0o600


def test_save_invalid_is_not_written(store):
    before = store.config_path.read_text(encoding="utf-8")
    snapshot = store.load()
    snapshot.raw["routes"][0]["producer"] = "Unbekannt"

    with pytest.raises(config.ConfigError, match="unknown producer"):
        store.save(snapshot.raw, snapshot.revision)

    assert store.config_path.read_text(encoding="utf-8") == before
    assert not store.backups()


def test_conflict(store):
    snapshot = store.load()
    store.config_path.write_text(
        store.config_path.read_text(encoding="utf-8") + "\n# edited\n",
        encoding="utf-8",
    )
    with pytest.raises(ConflictError):
        store.save(snapshot.raw, snapshot.revision)


def test_conflict_on_secrets_change(store):
    snapshot = store.load()
    store.secrets_path.write_text("x: y\n", encoding="utf-8")
    with pytest.raises(ConflictError):
        store.save(snapshot.raw, snapshot.revision)


def test_save_with_secrets(store):
    snapshot = store.load()
    snapshot.raw["consumers"][0]["params"]["token"] = config.SecretRef("tc")

    store.save(snapshot.raw, snapshot.revision, secrets={"tc": "S3CRET"})

    assert "token: !secret tc" in store.config_path.read_text(encoding="utf-8")
    assert stat.S_IMODE(store.secrets_path.stat().st_mode) == 0o600
    cfg = config.load(store.config_path)
    assert cfg.consumers[0].params.token.get_secret_value() == "S3CRET"


def test_missing_secret_is_rejected(store):
    snapshot = store.load()
    snapshot.raw["consumers"][0]["params"]["token"] = config.SecretRef("tc")
    with pytest.raises(config.ConfigError, match="secret 'tc' not found"):
        store.save(snapshot.raw, snapshot.revision)


def test_backups_are_limited(store, monkeypatch):
    monkeypatch.setattr(configstore, "BACKUP_COUNT", 3)
    for i in range(5):
        snapshot = store.load()
        snapshot.raw["routes"][0]["description"] = f"v{i}"
        store.save(snapshot.raw, snapshot.revision)
    backups = store.backups()
    assert len(backups) == 3
    # newest first: the file before the last save had description v3
    newest = yaml.load(
        backups[0].path.read_text(encoding="utf-8"), Loader=config.ConfigLoader
    )
    assert newest["routes"][0]["description"] == "v3"


def test_restore(store):
    original = store.load()
    snapshot = store.load()
    snapshot.raw["routes"][0]["description"] = "Neu"
    store.save(snapshot.raw, snapshot.revision)

    [backup] = store.backups()
    store.restore(backup.name, store.load().revision)

    assert store.load().raw["routes"] == original.raw["routes"]
    assert len(store.backups()) == 2


def test_reload_sends_sighup(store, monkeypatch):
    def run(cmd, **kwargs):
        assert cmd[:2] == ["systemctl", "show"]
        return subprocess.CompletedProcess(cmd, 0, "4242\n", "")

    signals = []
    monkeypatch.setattr(configstore.subprocess, "run", run)
    monkeypatch.setattr(
        configstore.os, "kill", lambda pid, sig: signals.append((pid, sig))
    )

    message = store.reload_gateway()

    assert signals == [(4242, signal.SIGHUP)]
    assert "lädt die Konfiguration neu" in message


def test_gateway_cmdline():
    assert configstore.is_gateway_cmdline(
        b"/opt/fsg/venv/bin/firestation-gw\0--config\0config.yaml\0"
    )
    assert configstore.is_gateway_cmdline(
        b"/opt/fsg/venv/bin/python3\0/opt/fsg/venv/bin/firestation-gw\0"
    )
    assert not configstore.is_gateway_cmdline(
        b"/usr/bin/python3\0-m\0pytest\0/home/firestation-gw/tests\0"
    )
    assert not configstore.is_gateway_cmdline(
        b"/opt/fsg/venv/bin/firestation-gw-web\0"
    )


def test_reload_without_systemd_uses_status_pid(tmp_path, no_systemd):
    status = tmp_path / "status.json"
    status.write_text(f'{{"pid": {os.getpid()}}}', encoding="utf-8")
    store = ConfigStore(tmp_path / "config.yaml", status_path=status)
    # the test process is pytest, not the gateway: no SIGHUP to it
    assert store._gateway_pid() is None
    assert "Gateway läuft nicht" in store.reload_gateway()


def test_route_keys_are_ordered(store):
    snapshot = store.load()
    snapshot.raw["routes"][0]["enabled"] = False
    store.save(snapshot.raw, snapshot.revision)
    text = store.config_path.read_text(encoding="utf-8")
    route = text[text.index("- producer: RWM"):]
    assert route.index("enabled: false") < route.index("actions:")


def test_check_text(store):
    text = EXAMPLE_FILE.read_text(encoding="utf-8")
    assert store.check_text(text).version == 2
    assert store.check_text(V1_FILE.read_text(encoding="utf-8")).version == 1
    with pytest.raises(config.ConfigError, match="Kein gültiges YAML"):
        store.check_text("producers: [")
    with pytest.raises(config.ConfigError, match="unknown producer type"):
        store.check_text(text.replace("type: genius", "type: genus"))


def test_save_text_keeps_comments(store):
    text = "# Kommentar bleibt\n" + EXAMPLE_FILE.read_text(encoding="utf-8")
    store.save_text(text, store.load().revision)
    assert store.config_path.read_text(encoding="utf-8") == text
    assert len(store.backups()) == 1


def test_save_text_invalid_or_conflict(store):
    before = store.config_path.read_text(encoding="utf-8")
    with pytest.raises(config.ConfigError):
        store.save_text("version: 2\nproducers: 5\n", store.load().revision)
    with pytest.raises(ConflictError):
        store.save_text(before, "outdated")
    assert store.config_path.read_text(encoding="utf-8") == before
    assert not store.backups()
