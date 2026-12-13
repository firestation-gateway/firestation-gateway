import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import yaml

import firestation_gateway
from firestation_gateway import config, core
from firestation_gateway.gateway import Runner
from firestation_gateway.plugin import (
    ActionParams,
    Consumer,
    DeliveryError,
    Event,
    Producer,
)
from firestation_gateway.status import Status

EXAMPLE_FILE = (
    Path(firestation_gateway.__file__).parent / core.CONFIG_EXAMPLE_FILE
)


def _wait_for(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timeout"
        time.sleep(0.02)


@pytest.fixture
def fast_loop(monkeypatch):
    monkeypatch.setattr("firestation_gateway.gateway.LOOP_INTERVAL", 0.05)


@pytest.fixture
def config_file(tmp_path):
    path = tmp_path / "config.yaml"
    shutil.copy(EXAMPLE_FILE, path)
    return path


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class StartedRunner:
    def __init__(self, runner):
        self.runner = runner
        self.result = []
        self.thread = threading.Thread(
            target=lambda: self.result.append(runner.run())
        )

    def __enter__(self):
        self.thread.start()
        _wait_for(lambda: self.runner.status.snapshot()["state"] == "running")
        return self.runner

    def __exit__(self, *exc):
        self.runner.request_stop()
        self.thread.join(10.0)


def _runner(config_file, tmp_path, load=None):
    cfg = config.load(config_file)
    status = Status(tmp_path / "status.json")
    return Runner(
        cfg, load or (lambda: config.load(config_file)), config_file, status
    )


def test_status_contains_events_and_deliveries(config_file, tmp_path, fast_loop):
    runner = _runner(config_file, tmp_path)
    with StartedRunner(runner):
        rwm = next(p for p in runner.gateway.producers if p.name == "RWM")
        rwm.emit("alarm")
        _wait_for(lambda: len(runner.status.snapshot()["deliveries"]) == 2)
        time.sleep(0.2)
        status = _read(tmp_path / "status.json")

    assert status["state"] == "running"
    assert status["healthy"] is True
    assert status["config"]["version"] == 2
    assert [p["name"] for p in status["producers"]] == ["Input1", "RWM"]
    assert {c["name"]: c["testmode"] for c in status["consumers"]} == {
        "Tetracontrol": True,
        "Connect": True,
    }
    assert status["events"][0]["producer"] == "RWM"
    assert status["events"][0]["event"] == "alarm"
    last = status["last_delivery"]
    assert last["Tetracontrol"]["ok"] is True
    assert last["Tetracontrol"]["message"] == "testmode"
    assert last["Connect"]["event"] == "RWM_alarm"
    # no secrets in the status
    assert "XYZ" not in json.dumps(status)

    assert _read(tmp_path / "status.json")["state"] == "stopped"


class FailingConsumer(Consumer):
    def handle(self, event: Event, action: ActionParams):
        raise DeliveryError("SDS not sent: 401 Unauthorized")


def test_failed_delivery_in_status():
    status = Status(None)
    consumer = FailingConsumer("Failing", report=status.delivery)

    consumer.handle_event(Event("RWM", "alarm"), ActionParams())

    [entry] = status.snapshot()["deliveries"]
    assert entry["ok"] is False
    assert entry["consumer"] == "Failing"
    assert entry["message"] == "SDS not sent: 401 Unauthorized"


def test_reload_valid_config(config_file, tmp_path, fast_loop):
    runner = _runner(config_file, tmp_path)
    with StartedRunner(runner):
        old_gateway = runner.gateway
        raw = yaml.safe_load(config_file.read_text(encoding="utf-8"))
        del raw["producers"][0]  # remove Input1
        config_file.write_text(yaml.safe_dump(raw), encoding="utf-8")

        runner.request_reload()
        _wait_for(lambda: runner.status.snapshot()["reload"] is not None)

        status = runner.status.snapshot()
        assert status["reload"]["ok"] is True
        assert runner.gateway is not old_gateway
        assert [p.name for p in runner.gateway.producers] == ["RWM"]
        assert not any(p.is_alive() for p in old_gateway.producers)
        assert all(p.is_alive() for p in runner.gateway.producers)


def test_reload_invalid_config_keeps_running(config_file, tmp_path, fast_loop):
    runner = _runner(config_file, tmp_path)
    with StartedRunner(runner):
        old_gateway = runner.gateway
        config_file.write_text("version: 2\nproducers: 5\n", encoding="utf-8")

        runner.request_reload()
        _wait_for(lambda: runner.status.snapshot()["reload"] is not None)

        status = runner.status.snapshot()
        assert status["reload"]["ok"] is False
        assert status["reload"]["errors"][0].startswith("config.producers")
        assert runner.gateway is old_gateway
        assert all(p.is_alive() for p in old_gateway.producers)


class BrokenProducer(Producer):
    def setup(self):
        raise OSError("GPIO line busy")


def test_reload_start_failure_uses_old_config(config_file, tmp_path, fast_loop):
    broken = config.GatewayConfig(
        producers=[
            config.PluginSpec(BrokenProducer, "X", BrokenProducer.Params())
        ],
        consumers=[],
        routes=[],
    )
    runner = _runner(config_file, tmp_path, load=lambda: broken)
    with StartedRunner(runner):
        runner.request_reload()
        _wait_for(lambda: runner.status.snapshot()["reload"] is not None)

        status = runner.status.snapshot()
        assert status["reload"]["ok"] is False
        assert "GPIO line busy" in status["reload"]["errors"][0]
        assert [p.name for p in runner.gateway.producers] == ["Input1", "RWM"]
        assert status["state"] == "running"


def test_sighup_reloads(config_file, tmp_path):
    status_file = tmp_path / "status.json"
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "from firestation_gateway import main; main()",
            "--config",
            str(config_file),
            "--status-file",
            str(status_file),
        ],
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_for(
            lambda: status_file.exists()
            and _read(status_file)["state"] == "running",
            timeout=10,
        )
        raw = yaml.safe_load(config_file.read_text(encoding="utf-8"))
        raw["producers"][0]["name"] = "Input2"
        config_file.write_text(yaml.safe_dump(raw), encoding="utf-8")

        os.kill(proc.pid, signal.SIGHUP)
        _wait_for(lambda: _read(status_file)["reload"] is not None, timeout=10)
        status = _read(status_file)
        assert status["reload"]["ok"] is True
        assert [p["name"] for p in status["producers"]] == ["Input2", "RWM"]

        os.kill(proc.pid, signal.SIGTERM)
        assert proc.wait(timeout=10) == 0
    finally:
        proc.kill()
    assert _read(status_file)["state"] == "stopped"



def test_reload_result_is_reported_after_restart(config_file, tmp_path, fast_loop):
    """The status reports the reload only when the plugins run again.

    Before, a failed reload was reported before the old configuration was
    started again, so the status said 'done' while no gateway ran.
    """
    broken = config.GatewayConfig(
        producers=[
            config.PluginSpec(BrokenProducer, "X", BrokenProducer.Params())
        ],
        consumers=[],
        routes=[],
    )
    runner = _runner(config_file, tmp_path, load=lambda: broken)
    gateways_on_report = []
    set_reload = runner.status.set_reload

    def record(*args, **kwargs):
        gateways_on_report.append(runner.gateway)
        set_reload(*args, **kwargs)

    runner.status.set_reload = record
    with StartedRunner(runner):
        runner.request_reload()
        _wait_for(lambda: runner.status.snapshot()["reload"] is not None)

    assert len(gateways_on_report) == 1
    assert gateways_on_report[0] is not None
