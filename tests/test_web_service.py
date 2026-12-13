import json
import re
import subprocess

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from firestation_gateway.web import app as web_app  # noqa: E402
from firestation_gateway.web import auth  # noqa: E402
from firestation_gateway.web import service as web_service  # noqa: E402

PASSWORD = "geheim123"
UNIT = "firestation-gateway.service"
# before conftest.py replaces it
REAL_SYSTEMCTL = web_service.ServiceControl._systemctl


class FakeSystemctl:
    """Replaces ServiceControl._systemctl, records the calls."""

    def __init__(self):
        self.load_state = "loaded"
        self.active = "active"
        self.returncode = 0
        self.stderr = ""
        self.calls = []

    def __call__(self, *args):  # class attribute: no self of ServiceControl
        cmd = ["systemctl", "--no-ask-password", *args]
        self.calls.append(list(args))
        if args[0] == "show":
            out = f"LoadState={self.load_state}\nActiveState={self.active}\n"
            return subprocess.CompletedProcess(cmd, 0, out, "")
        return subprocess.CompletedProcess(cmd, self.returncode, "", self.stderr)

    @property
    def controls(self):
        return [c for c in self.calls if c[0] != "show"]


@pytest.fixture
def systemctl(monkeypatch):
    fake = FakeSystemctl()
    monkeypatch.setattr(web_service.ServiceControl, "_systemctl", fake)
    return fake


@pytest.fixture
def client(tmp_path, systemctl):
    web_config = tmp_path / "web.yaml"
    auth.WebConfig(web_config).set_password(PASSWORD)
    (tmp_path / "status.json").write_text(json.dumps({}), encoding="utf-8")
    settings = web_app.WebSettings(
        config_path=tmp_path / "config.yaml",
        status_path=tmp_path / "status.json",
        web_config_path=web_config,
        https=False,
    )
    client = TestClient(web_app.create_app(settings))
    page = client.get("/login").text
    csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    client.post("/login", data={"password": PASSWORD, "csrf": csrf})
    return client


def _csrf(client, url="/"):
    return re.search(r'name="csrf" value="([^"]+)"', client.get(url).text).group(1)


# --- ServiceControl ---


def test_state(systemctl):
    control = web_service.ServiceControl(UNIT)
    state = control.state()
    assert state.running and not state.stopped and not state.busy
    assert systemctl.calls == [["show", "--property", "LoadState,ActiveState", UNIT]]

    systemctl.active = "failed"
    assert control.state().stopped
    systemctl.active = "activating"
    assert control.state().busy


def test_state_unit_not_installed(systemctl):
    systemctl.load_state = "not-found"
    state = web_service.ServiceControl(UNIT).state()
    assert not state.known
    assert not (state.running or state.stopped or state.busy)


def test_state_without_systemd(monkeypatch):
    def run(*args, **kwargs):
        raise FileNotFoundError("systemctl")

    monkeypatch.setattr(web_service.ServiceControl, "_systemctl", REAL_SYSTEMCTL)
    monkeypatch.setattr(web_service.subprocess, "run", run)
    assert web_service.ServiceControl(UNIT).state() == web_service.UNKNOWN


def test_control_does_not_wait(systemctl):
    ok, message = web_service.ServiceControl(UNIT).control("restart")
    assert ok
    assert "neu gestartet" in message
    assert systemctl.controls == [["--no-block", "restart", UNIT]]


def test_control_without_permission(systemctl):
    systemctl.returncode = 1
    systemctl.stderr = (
        "Failed to start firestation-gateway.service: Interactive "
        "authentication required."
    )
    ok, message = web_service.ServiceControl(UNIT).control("start")
    assert not ok
    assert "polkit" in message


def test_control_unknown_verb(systemctl):
    with pytest.raises(ValueError):
        web_service.ServiceControl(UNIT).control("enable")
    assert systemctl.controls == []


# --- web pages ---


def test_running_shows_restart_and_stop(client):
    page = client.get("/").text
    assert 'action="/service/restart"' in page
    assert 'href="/service/stop"' in page
    assert 'action="/service/start"' not in page


def test_stopped_shows_start_and_banner_everywhere(client, systemctl):
    systemctl.active = "inactive"
    page = client.get("/").text
    assert "Das Gateway ist gestoppt." in page
    assert 'action="/service/start"' in page
    assert 'action="/service/restart"' not in page
    assert "Das Gateway ist gestoppt." in client.get("/help").text

    systemctl.active = "failed"
    assert "Das Gateway ist ausgefallen." in client.get("/status/fragment").text


def test_busy_shows_no_buttons(client, systemctl):
    systemctl.active = "activating"
    page = client.get("/status/fragment").text
    assert "Das Gateway wird gestartet" in page
    assert "/service/" not in page


def test_without_systemd_no_buttons(client, systemctl):
    systemctl.load_state = "not-found"
    page = client.get("/").text
    assert "/service/" not in page
    assert "Das Gateway läuft nicht" in page


def test_restart(client, systemctl):
    response = client.post(
        "/service/restart", data={"csrf": _csrf(client)}, follow_redirects=False
    )
    assert response.status_code == 303
    assert systemctl.controls == [["--no-block", "restart", UNIT]]
    assert "Das Gateway wird neu gestartet." in client.get("/").text
    assert "Das Gateway wird neu gestartet." not in client.get("/").text


def test_start_error_is_shown(client, systemctl):
    systemctl.active = "inactive"
    systemctl.returncode = 1
    systemctl.stderr = "Access denied"
    # the redirect shows the message once
    page = client.post("/service/start", data={"csrf": _csrf(client)}).text
    assert "Starten fehlgeschlagen" in page
    assert "polkit" in page


def test_stop_needs_confirmation_page(client, systemctl):
    page = client.get("/service/stop").text
    assert "keine Alarme weitergeleitet" in page
    assert systemctl.controls == []

    client.post("/service/stop", data={"csrf": _csrf(client, "/service/stop")})
    assert systemctl.controls == [["--no-block", "stop", UNIT]]


def test_control_requires_csrf(client, systemctl):
    for verb in web_service.VERBS:
        response = client.post(f"/service/{verb}", data={"csrf": "wrong"})
        assert response.status_code == 403
    assert systemctl.controls == []


def test_control_requires_login(tmp_path, systemctl):
    web_config = tmp_path / "web.yaml"
    auth.WebConfig(web_config).set_password(PASSWORD)
    settings = web_app.WebSettings(
        config_path=tmp_path / "config.yaml",
        status_path=tmp_path / "status.json",
        web_config_path=web_config,
        https=False,
    )
    client = TestClient(web_app.create_app(settings))
    page = client.get("/login").text
    csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    assert "/service/" not in page
    response = client.post(
        "/service/start", data={"csrf": csrf}, follow_redirects=False
    )
    assert response.headers["location"] == "/login"
    assert systemctl.calls == []
