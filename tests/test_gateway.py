import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import firestation_gateway
from firestation_gateway import config, core
from firestation_gateway.gateway import Gateway, Runner
from firestation_gateway.plugin import (
    ActionParams,
    Consumer,
    Event,
    Producer,
)

EXAMPLE_FILE = (
    Path(firestation_gateway.__file__).parent / core.CONFIG_EXAMPLE_FILE
)


class SlowConsumer(Consumer):
    def setup(self):
        self.handled = []

    def handle(self, event: Event, action: ActionParams):
        time.sleep(0.05)
        self.handled.append(event.name)


def test_queued_events_are_handled_on_stop():
    consumer = SlowConsumer("Slow")
    consumer.start()
    for i in range(10):
        consumer.submit(Event("X", f"e{i}"))

    consumer.stop()
    consumer.join(timeout=5.0)

    assert not consumer.is_alive()
    assert len(consumer.handled) == 10


def _runner(cfg):
    return Runner(cfg, lambda: cfg, EXAMPLE_FILE)


def test_run_until_stop_requested():
    runner = _runner(config.load(EXAMPLE_FILE))
    thread = threading.Thread(target=runner.run)
    thread.start()
    time.sleep(0.3)
    gateway = runner.gateway
    assert all(p.is_alive() for p in gateway.producers + gateway.consumers)

    runner.request_stop()
    thread.join(timeout=5.0)

    assert not thread.is_alive()
    assert not any(p.is_alive() for p in gateway.producers + gateway.consumers)


def test_sigterm_stops_gateway(tmp_path):
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "from firestation_gateway import main; main()",
            "--config",
            str(EXAMPLE_FILE),
            "--status-file",
            str(tmp_path / "status.json"),
        ],
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        # wait until started
        deadline = time.monotonic() + 10
        output = ""
        while "Start Firestation-Gateway" not in output:
            assert time.monotonic() < deadline, output
            output += proc.stderr.readline()
        time.sleep(0.5)

        os.kill(proc.pid, signal.SIGTERM)
        _, rest = proc.communicate(timeout=10)
    finally:
        proc.kill()

    assert proc.returncode == 0
    assert "Received SIGTERM" in rest
    assert "Stopped" in rest


class CrashingProducer(Producer):
    def run(self):
        self.heartbeat()
        raise RuntimeError("GPIO error")


class HangingProducer(Producer):
    def run(self):
        self.heartbeat()
        while self.running:
            time.sleep(0.01)  # no heartbeat any more


class BusyConsumer(Consumer):
    def handle(self, event, action):
        time.sleep(0.5)


def _specs(classes):
    return [config.PluginSpec(cls, cls.__name__, cls.Params()) for cls in classes]


def _cfg(producers=(), consumers=()):
    return config.GatewayConfig(
        producers=_specs(producers), consumers=_specs(consumers), routes=[]
    )


def _run(runner, timeout=5.0):
    result = []
    thread = threading.Thread(target=lambda: result.append(runner.run()))
    thread.start()
    thread.join(timeout)
    runner.request_stop()
    thread.join(timeout)
    return result


def test_crashed_producer_stops_gateway(monkeypatch):
    monkeypatch.setattr("firestation_gateway.gateway.LOOP_INTERVAL", 0.05)
    monkeypatch.setattr(threading, "excepthook", lambda args: None)
    runner = _runner(_cfg(producers=[CrashingProducer]))

    assert _run(runner) == [False]
    assert runner.gateway.check_health() == [
        "CrashingProducer: thread is not running"
    ]


def test_hanging_producer_is_unhealthy(monkeypatch):
    monkeypatch.setattr("firestation_gateway.gateway.LOOP_INTERVAL", 0.05)
    monkeypatch.setattr("firestation_gateway.plugin.HEARTBEAT_TIMEOUT", 0.2)
    runner = _runner(_cfg(producers=[HangingProducer]))

    assert _run(runner) == [False]


def test_busy_consumer_is_unhealthy(monkeypatch):
    monkeypatch.setattr("firestation_gateway.plugin.BUSY_TIMEOUT", 0.2)
    consumer = BusyConsumer("Busy")
    consumer.start()
    assert consumer.health() is None

    consumer.submit(Event("X", "alarm"))
    time.sleep(0.35)
    assert consumer.health().startswith("handling an event for")

    consumer.stop()
    consumer.join(2.0)
    assert consumer.health() == "thread is not running"


def test_healthy_gateway(monkeypatch):
    monkeypatch.setattr("firestation_gateway.gateway.LOOP_INTERVAL", 0.05)
    gateway = Gateway(config.load(EXAMPLE_FILE))
    gateway.start()
    try:
        time.sleep(0.3)
        assert gateway.check_health() == []
    finally:
        gateway.stop()
