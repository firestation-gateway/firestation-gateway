import socket
import threading
import time
from pathlib import Path

import pytest

import firestation_gateway
from firestation_gateway import config, core, systemd
from firestation_gateway.gateway import Runner

EXAMPLE_FILE = (
    Path(firestation_gateway.__file__).parent / core.CONFIG_EXAMPLE_FILE
)


@pytest.fixture
def notify_socket(tmp_path, monkeypatch):
    path = tmp_path / "notify.sock"
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    sock.bind(str(path))
    sock.settimeout(0.1)
    monkeypatch.setenv("NOTIFY_SOCKET", str(path))

    def received():
        messages = []
        while True:
            try:
                messages.append(sock.recv(1024).decode())
            except TimeoutError:
                return messages

    yield received
    sock.close()


def test_notify_without_systemd(monkeypatch):
    monkeypatch.delenv("NOTIFY_SOCKET", raising=False)
    assert systemd.notify("READY=1") is False


def test_notify(notify_socket):
    assert systemd.notify("READY=1") is True
    assert notify_socket() == ["READY=1"]


def test_notify_error_is_not_raised(monkeypatch, tmp_path):
    monkeypatch.setenv("NOTIFY_SOCKET", str(tmp_path / "missing.sock"))
    assert systemd.notify("READY=1") is False


def test_gateway_notifies_systemd(notify_socket, monkeypatch):
    monkeypatch.setattr("firestation_gateway.gateway.LOOP_INTERVAL", 0.05)
    cfg = config.load(EXAMPLE_FILE)
    runner = Runner(cfg, lambda: cfg, EXAMPLE_FILE)
    thread = threading.Thread(target=runner.run)
    thread.start()
    time.sleep(0.3)
    runner.request_stop()
    thread.join(5.0)

    messages = notify_socket()
    assert messages[0] == "READY=1"
    assert messages[-1] == "STOPPING=1"
    assert messages.count("WATCHDOG=1") >= 3
