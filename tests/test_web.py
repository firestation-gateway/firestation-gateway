import datetime
import json
import re
import stat
import subprocess

import pytest
from click.testing import CliRunner

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from firestation_gateway.web import app as web_app  # noqa: E402
from firestation_gateway.web import auth, cli  # noqa: E402

PASSWORD = "geheim123"


def _now(offset=0.0):
    t = datetime.datetime.now().astimezone() + datetime.timedelta(
        seconds=offset
    )
    return t.isoformat(timespec="seconds")


def _status(**values):
    status = {
        "version": "1.0.0",
        "pid": 1,
        "started": _now(-60),
        "updated": _now(),
        "state": "running",
        "config": {"path": "/opt/fsg/config.yaml", "version": 2, "loaded": _now(-60)},
        "reload": None,
        "healthy": True,
        "problems": [],
        "producers": [{"name": "RWM", "type": "genius"}],
        "consumers": [
            {"name": "Tetracontrol", "type": "tetracontrol", "testmode": False},
            {"name": "Connect", "type": "connect", "testmode": True},
        ],
        "events": [{"time": _now(-5), "producer": "RWM", "event": "alarm"}],
        "deliveries": [],
        "last_delivery": {},
    }
    status.update(values)
    return status


@pytest.fixture
def paths(tmp_path):
    web_config = tmp_path / "web.yaml"
    auth.WebConfig(web_config).set_password(PASSWORD)
    return {
        "config": tmp_path / "config.yaml",
        "status": tmp_path / "status.json",
        "web_config": web_config,
    }


def _write_status(paths, status):
    paths["status"].write_text(json.dumps(status), encoding="utf-8")


@pytest.fixture
def client(paths):
    settings = web_app.WebSettings(
        config_path=paths["config"],
        status_path=paths["status"],
        web_config_path=paths["web_config"],
        https=False,
    )
    return TestClient(web_app.create_app(settings))


def _csrf(client, url="/login"):
    page = client.get(url).text
    return re.search(r'name="csrf" value="([^"]+)"', page).group(1)


def _login(client, password=PASSWORD):
    return client.post(
        "/login",
        data={"password": password, "csrf": _csrf(client)},
        follow_redirects=False,
    )


@pytest.fixture
def logged_in(client):
    assert _login(client).status_code == 303
    return client


# --- auth ---


def test_password_hash():
    hashed = auth.hash_password(PASSWORD)
    assert hashed.startswith("scrypt$")
    assert PASSWORD not in hashed
    assert auth.verify_password(PASSWORD, hashed)
    assert not auth.verify_password("falsch", hashed)
    assert not auth.verify_password(PASSWORD, "kaputt")


def test_web_config_file_is_private(paths):
    mode = stat.S_IMODE(paths["web_config"].stat().st_mode)
    assert mode == 0o600


def test_short_password_rejected(paths):
    with pytest.raises(ValueError, match="mindestens 8"):
        auth.WebConfig(paths["web_config"]).set_password("kurz")


def test_no_password_set(tmp_path):
    settings = web_app.WebSettings(
        config_path=tmp_path / "config.yaml",
        status_path=tmp_path / "status.json",
        web_config_path=tmp_path / "web.yaml",
    )
    with pytest.raises(RuntimeError, match="--set-password"):
        web_app.create_app(settings)


def test_login_required(client):
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"

    # htmx requests get a redirect header
    response = client.get("/status/fragment", headers={"HX-Request": "true"})
    assert response.headers["HX-Redirect"] == "/login"

    assert client.get("/api/status", follow_redirects=False).status_code == 303


def test_login_wrong_password(client):
    response = _login(client, "falsch")
    assert response.status_code == 200
    assert "Falsches Passwort" in response.text
    assert client.get("/", follow_redirects=False).status_code == 303


def test_login_and_logout(client):
    response = _login(client)
    assert response.status_code == 303
    assert client.get("/", follow_redirects=False).status_code == 200

    csrf = _csrf(client, "/")
    client.post("/logout", data={"csrf": csrf}, follow_redirects=False)
    assert client.get("/", follow_redirects=False).status_code == 303


def test_login_without_csrf(client):
    response = client.post("/login", data={"password": PASSWORD})
    assert response.status_code == 403


def test_login_rate_limit(client):
    for _ in range(auth.LoginLimiter.MAX_FAILURES):
        _login(client, "falsch")
    response = _login(client)  # correct password, but blocked
    assert "Zu viele Fehlversuche" in response.text
    assert client.get("/", follow_redirects=False).status_code == 303


def test_change_password(logged_in, paths):
    other = TestClient(logged_in.app)
    assert _login(other).status_code == 303

    csrf = _csrf(logged_in, "/password")
    response = logged_in.post(
        "/password",
        data={"csrf": csrf, "current": "falsch", "new": "neu12345", "repeat": "neu12345"},
    )
    assert "aktuelle Passwort ist falsch" in response.text

    response = logged_in.post(
        "/password",
        data={"csrf": csrf, "current": PASSWORD, "new": "neu12345", "repeat": "anders123"},
    )
    assert "stimmen nicht überein" in response.text

    response = logged_in.post(
        "/password",
        data={"csrf": csrf, "current": PASSWORD, "new": "neu12345", "repeat": "neu12345"},
    )
    assert "wurde geändert" in response.text

    # this session stays logged in, the other one is logged out
    assert logged_in.get("/", follow_redirects=False).status_code == 200
    assert other.get("/", follow_redirects=False).status_code == 303
    # new password is stored
    assert auth.WebConfig(paths["web_config"]).check_password("neu12345")


def test_security_headers(client):
    response = client.get("/login")
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]
    assert "fsg_session" in response.headers["set-cookie"]
    assert "samesite=strict" in response.headers["set-cookie"].lower()


def test_static_files(client):
    assert client.get(f"/static/{web_app.HTMX_FILE}").status_code == 200
    assert client.get("/static/style.css").status_code == 200
    assert client.get("/static/log.js").status_code == 200


# --- status ---


def test_status_without_file(logged_in):
    page = logged_in.get("/").text
    assert "Das Gateway läuft nicht" in page
    assert "Keine Statusdatei" in page


def test_status_running(logged_in, paths):
    _write_status(
        paths,
        _status(
            last_delivery={
                "Tetracontrol": {
                    "time": _now(-5),
                    "consumer": "Tetracontrol",
                    "event": "RWM_alarm",
                    "ok": False,
                    "message": "SDS not sent: 401 Unauthorized",
                }
            }
        ),
    )
    page = logged_in.get("/").text
    assert "Das Gateway läuft." in page
    assert "Testmodus aktiv:</strong> Connect" in page
    assert "SDS not sent: 401 Unauthorized" in page
    assert "RWM" in page

    fragment = logged_in.get("/status/fragment").text
    assert "<html" not in fragment
    assert "Das Gateway läuft." in fragment

    assert logged_in.get("/api/status").json()["running"] is True


def test_status_outdated_file(logged_in, paths):
    _write_status(paths, _status(updated=_now(-120)))
    assert "Das Gateway läuft nicht" in logged_in.get("/").text


def test_status_unhealthy_and_reload_error(logged_in, paths):
    _write_status(
        paths,
        _status(
            healthy=False,
            problems=["RWM: no heartbeat for 12s"],
            reload={"time": _now(), "ok": False, "errors": ["config.producers: ..."]},
        ),
    )
    page = logged_in.get("/").text
    assert "Störung:</strong> RWM: no heartbeat for 12s" in page
    assert "Neuladen der Konfiguration fehlgeschlagen" in page


def test_status_is_escaped(logged_in, paths):
    _write_status(paths, _status(producers=[{"name": "<script>x</script>", "type": "genius"}]))
    page = logged_in.get("/").text
    assert "<script>x</script>" not in page
    assert "&lt;script&gt;" in page


# --- log ---


def test_log(logged_in, monkeypatch):
    def run(cmd, **kwargs):
        assert cmd[0] == "journalctl"
        assert "firestation-gateway.service" in cmd
        return subprocess.CompletedProcess(cmd, 0, "line 1\nline 2\n", "")

    monkeypatch.setattr(web_app.subprocess, "run", run)
    page = logged_in.get("/log").text
    assert "line 1\nline 2" in page
    assert 'id="log-view"' in page
    assert '<script src="/static/log.js" defer></script>' in page


def test_log_without_permission(logged_in, monkeypatch):
    def run(cmd, **kwargs):
        return subprocess.CompletedProcess(
            cmd,
            0,
            "-- No entries --",
            "Hint: You are currently not seeing messages from other users "
            "and the system.",
        )

    monkeypatch.setattr(web_app.subprocess, "run", run)
    assert "systemd-journal" in logged_in.get("/log/fragment").text


# --- cli ---


def test_cli_set_password(tmp_path):
    web_config = tmp_path / "web.yaml"
    result = CliRunner().invoke(
        cli.main,
        ["--set-password", "--web-config", str(web_config)],
        input="sicher123\nsicher123\n",
    )
    assert result.exit_code == 0, result.output
    assert auth.WebConfig(web_config).check_password("sicher123")


def test_cli_without_password(tmp_path):
    result = CliRunner().invoke(
        cli.main, ["--config", str(tmp_path / "config.yaml")]
    )
    assert result.exit_code == 1
    assert "--set-password" in result.output
