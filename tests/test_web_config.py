import html
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

import firestation_gateway  # noqa: E402
from firestation_gateway import config, core  # noqa: E402
from firestation_gateway.web import app as web_app  # noqa: E402
from firestation_gateway.web import auth, configstore  # noqa: E402

EXAMPLE_FILE = (
    Path(firestation_gateway.__file__).parent / core.CONFIG_EXAMPLE_FILE
)
PASSWORD = "geheim123"


@pytest.fixture(autouse=True)
def no_systemd(monkeypatch):
    def run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, "0\n", "")

    monkeypatch.setattr(configstore.subprocess, "run", run)


@pytest.fixture
def config_file(tmp_path):
    path = tmp_path / "config.yaml"
    shutil.copy(EXAMPLE_FILE, path)
    return path


@pytest.fixture
def client(tmp_path, config_file):
    auth.WebConfig(tmp_path / "web.yaml").set_password(PASSWORD)
    settings = web_app.WebSettings(
        config_path=config_file,
        status_path=tmp_path / "status.json",
        web_config_path=tmp_path / "web.yaml",
        https=False,
    )
    client = TestClient(web_app.create_app(settings))
    page = client.get("/login").text
    csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    client.post("/login", data={"password": PASSWORD, "csrf": csrf})
    return client


def _tokens(client, url):
    page = client.get(url).text
    csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    match = re.search(r'name="revision" value="([^"]+)"', page)
    return {"csrf": csrf, "revision": match.group(1) if match else ""}


def _post(client, url, form_url, data):
    return client.post(
        url, data={**_tokens(client, form_url), **data}, follow_redirects=False
    )


def _raw(path):
    return yaml.load(path.read_text(encoding="utf-8"), Loader=config.ConfigLoader)


def test_pages_require_login(tmp_path, config_file):
    auth.WebConfig(tmp_path / "web.yaml").set_password(PASSWORD)
    settings = web_app.WebSettings(
        config_path=config_file,
        status_path=tmp_path / "status.json",
        web_config_path=tmp_path / "web.yaml",
        https=False,
    )
    anonymous = TestClient(web_app.create_app(settings))
    for url in (
        "/config",
        "/config/producers/new",
        "/config/consumers/0",
        "/config/routes/0",
        "/config/routes/action",
        "/secrets",
        "/config/backups",
    ):
        response = anonymous.get(url, follow_redirects=False)
        assert response.status_code == 303, url
        assert response.headers["location"] == "/login"


def test_overview(client):
    page = client.get("/config").text
    assert "Input1" in page and "RWM" in page
    assert "Tetracontrol" in page and "Connect" in page
    assert "RWM → <code>alarm</code>" in page
    # tokens written directly in the example: masked and warned
    assert "XYZ" not in page and "ABC" not in page
    assert "token: ********" in page
    assert "Zugangsdaten stehen direkt in der Konfiguration" in page
    # links to YAML, backups, ... above the lists
    toolbar = page.index('class="toolbar"')
    assert toolbar < page.index("<h2>Erzeuger</h2>")
    lists = page.index("<h2>Erzeuger</h2>")
    for url in ("/config/yaml", "/config/download", "/config/backups", "/help"):
        # search after the toolbar: the header navigation links /help, too
        assert page.index(f'href="{url}"', toolbar) < lists


def test_new_producer(client, config_file):
    page = client.get("/config/producers/new").text
    assert "generic-input" in page and "genius" in page

    page = client.get("/config/producers/new?type=genius").text
    assert 'name="params.line"' in page
    assert "Selbsttest" in page  # event texts

    response = _post(
        client,
        "/config/producers/new",
        "/config/producers/new?type=genius",
        {"type": "genius", "name": "RWM2", "params.line": "23"},
    )
    assert response.status_code == 303
    producers = _raw(config_file)["producers"]
    assert producers[-1] == {"name": "RWM2", "type": "genius", "params": {"line": 23}}
    assert "Gateway läuft nicht" in client.get("/config").text  # flash


def test_new_producer_with_errors(client, config_file):
    before = config_file.read_text(encoding="utf-8")
    response = _post(
        client,
        "/config/producers/new",
        "/config/producers/new?type=genius",
        {"type": "genius", "name": "RWM", "params.line": ""},
    )
    assert response.status_code == 200
    assert "Der Name ist schon vergeben" in response.text
    assert "Pflichtfeld" in response.text
    assert config_file.read_text(encoding="utf-8") == before



def test_invalid_yaml_is_shown_again(client, config_file):
    before = config_file.read_text(encoding="utf-8")
    response = _post(
        client,
        "/config/producers/new",
        "/config/producers/new?type=schedule",
        {"type": "schedule", "name": "Probe", "params.at": '["07:30"]\n- "09:00"'},
    )
    assert response.status_code == 200
    assert "Kein gültiges YAML." in response.text
    assert "field-error\">Pflichtfeld" not in response.text
    assert "[&#34;07:30&#34;]\n- &#34;09:00&#34;" in response.text
    assert config_file.read_text(encoding="utf-8") == before



def test_gpio_line_used_twice_is_not_saved(client, config_file):
    response = _post(
        client,
        "/config/producers/new",
        "/config/producers/new?type=genius",
        {"type": "genius", "name": "RWM2", "params.line": "23"},
    )
    assert response.status_code == 303
    before = config_file.read_text(encoding="utf-8")
    response = _post(
        client,
        "/config/consumers/new",
        "/config/consumers/new?type=generic-output",
        {"type": "generic-output", "name": "Ausgang", "params.line": "23"},
    )
    assert response.status_code == 200
    assert (
        "GPIO line 23 of /dev/gpiochip0 is used by more than one plugin: "
        "producer &#39;RWM2&#39;, consumer &#39;Ausgang&#39;"
    ) in response.text
    assert config_file.read_text(encoding="utf-8") == before


def test_rename_consumer_updates_routes(client, config_file):
    response = _post(
        client,
        "/config/consumers/0",
        "/config/consumers/0",
        {
            "name": "TC",
            "params.url": "http://tc",
            "params.token": "__keep__",
            "params.testmode": "on",
        },
    )
    assert response.status_code == 303, response.text
    raw = _raw(config_file)
    assert raw["consumers"][0]["name"] == "TC"
    assert raw["consumers"][0]["params"]["token"] == "XYZ"  # kept
    consumers = [a["consumer"] for r in raw["routes"] for a in r["actions"]]
    assert "Tetracontrol" not in consumers
    assert consumers.count("TC") == 3


def test_delete_producer(client, config_file):
    response = _post(client, "/config/producers/1/delete", "/config", {})
    assert response.status_code == 303
    page = client.get("/config").text
    assert "wird noch in Routen verwendet" in page
    assert len(_raw(config_file)["producers"]) == 2

    _post(client, "/config/producers/0/delete", "/config", {})  # Input1
    assert [p["name"] for p in _raw(config_file)["producers"]] == ["RWM"]


def test_conflict(client, config_file):
    tokens = _tokens(client, "/config/producers/0")
    config_file.write_text(
        config_file.read_text(encoding="utf-8") + "\n# edited\n",
        encoding="utf-8",
    )
    response = client.post(
        "/config/producers/0",
        data={**tokens, "name": "Input1", "params.line": "-1", "params.time_alarm": "5000"},
    )
    assert "zwischenzeitlich geändert" in response.text
    assert config_file.read_text(encoding="utf-8").endswith("# edited\n")


def test_csrf_required(client):
    response = client.post(
        "/config/producers/0/delete", data={"revision": "x"}
    )
    assert response.status_code == 403


def test_new_route(client, config_file):
    page = client.get("/config/routes/new").text
    prefix = re.search(r'name="(actions-[0-9a-f]+)\.consumer"', page).group(1)

    # second action block from htmx
    block = client.get("/config/routes/action").text
    prefix2 = re.search(r'name="(actions-[0-9a-f]+)\.consumer"', block).group(1)
    assert prefix2 != prefix

    response = _post(
        client,
        "/config/routes/new",
        "/config/routes/new",
        {
            "producer": "Input1",
            "event": "alarm",
            "enabled": "on",
            "description": "BMA",
            f"{prefix}.consumer": "Tetracontrol",
            f"{prefix}.params.enabled": "on",
            f"{prefix}.params.type": "callout",
            f"{prefix}.params.dest": "0012345",
            f"{prefix}.params.text": "F-BMA",
            f"{prefix2}.consumer": "Connect",
            f"{prefix2}.params.enabled": "on",
            f"{prefix2}.params.keyword": "F-BMA",
            f"{prefix2}.params.address.zipcode": "01234",
            f"{prefix2}.params.address.city": "Teststadt",
        },
    )
    assert response.status_code == 303, response.text
    route = _raw(config_file)["routes"][-1]
    assert route == {
        "producer": "Input1",
        "event": "alarm",
        "description": "BMA",
        "actions": [
            {
                "consumer": "Tetracontrol",
                "params": {"type": "callout", "dest": "0012345", "text": "F-BMA"},
            },
            {
                "consumer": "Connect",
                "params": {
                    "keyword": "F-BMA",
                    "address": {"zipcode": "01234", "city": "Teststadt"},
                },
            },
        ],
    }


def test_route_with_field_error(client, config_file):
    page = client.get("/config/routes/0").text
    prefixes = re.findall(r'name="(actions-[0-9a-f]+)\.consumer"', page)
    assert len(prefixes) == 2
    response = _post(
        client,
        "/config/routes/0",
        "/config/routes/0",
        {
            "producer": "RWM",
            "event": "alarm",
            "enabled": "on",
            f"{prefixes[0]}.consumer": "Tetracontrol",
            f"{prefixes[0]}.params.dest": "12a",
            f"{prefixes[0]}.params.text": "x",
        },
    )
    assert response.status_code == 200
    assert "Nur Ziffern erlaubt" in response.text
    assert len(_raw(config_file)["routes"][0]["actions"]) == 2


def test_route_without_actions(client):
    response = _post(
        client,
        "/config/routes/0",
        "/config/routes/0",
        {"producer": "RWM", "event": "alarm"},
    )
    assert "Mindestens eine Aktion" in response.text


def test_route_fragments(client):
    page = client.get("/config/routes/events?producer=Input1").text
    assert 'value="alarm"' in page and 'value="selftest"' not in page

    page = client.get(
        "/config/routes/action?prefix=actions-abc1&actions-abc1.consumer=Connect"
    ).text
    assert 'name="actions-abc1.params.address.city"' in page
    assert client.get("/config/routes/remove").text == ""


def test_toggle_and_delete_route(client, config_file):
    _post(client, "/config/routes/1/toggle", "/config", {})
    assert _raw(config_file)["routes"][1]["enabled"] is False
    _post(client, "/config/routes/1/toggle", "/config", {})
    assert "enabled" not in _raw(config_file)["routes"][1]

    _post(client, "/config/routes/1/delete", "/config", {})
    assert [r["event"] for r in _raw(config_file)["routes"]] == ["alarm", "idle"]


def test_secrets(client, config_file):
    response = _post(
        client, "/secrets", "/secrets", {"name": "tc_token", "value": "S3CRET"}
    )
    assert response.status_code == 303
    secrets_file = config_file.parent / "secrets.yaml"
    assert yaml.safe_load(secrets_file.read_text()) == {"tc_token": "S3CRET"}
    assert stat.S_IMODE(secrets_file.stat().st_mode) == 0o600
    page = client.get("/secrets").text
    assert "tc_token" in page and "S3CRET" not in page

    # select the secret in the consumer
    page = client.get("/config/consumers/0").text
    assert '<option value="tc_token"' in page
    response = _post(
        client,
        "/config/consumers/0",
        "/config/consumers/0",
        {"name": "Tetracontrol", "params.url": "http://tc", "params.token": "tc_token"},
    )
    assert response.status_code == 303, response.text
    assert "token: !secret tc_token" in config_file.read_text(encoding="utf-8")

    # a used secret cannot be deleted
    _post(client, "/secrets/tc_token/delete", "/secrets", {})
    assert "wird noch verwendet" in client.get("/secrets").text
    assert "tc_token" in yaml.safe_load(secrets_file.read_text())


def test_invalid_secret_name(client):
    _post(client, "/secrets", "/secrets", {"name": "a b", "value": "x"})
    assert "nur Buchstaben, Ziffern" in client.get("/secrets").text


def test_backups_and_restore(client, config_file):
    original = _raw(config_file)
    _post(client, "/config/routes/0/toggle", "/config", {})
    page = client.get("/config/backups").text
    name = re.search(r"(config-\d{8}-\d{6}-\d+\.yaml)", page).group(1)

    response = _post(
        client, f"/config/backups/{name}/restore", "/config/backups", {}
    )
    assert response.status_code == 303
    assert _raw(config_file)["routes"] == original["routes"]
    assert "Sicherung wiederhergestellt" in client.get("/config/backups").text


def test_saved_config_is_valid_and_reloadable(client, config_file):
    _post(client, "/config/routes/0/toggle", "/config", {})
    cfg = config.load(config_file)
    assert cfg.routes[0].enabled is False


def test_digits_input_accepts_quotes_in_the_browser(client):
    # the server removes quotes around identifiers, so the browser check
    # (HTML pattern) must not reject them; German tooltip instead of the
    # browser's English message
    page = client.get("/config/routes/0").text
    inputs = re.findall(r'<input[^>]*name="actions-[0-9a-f]+\.params\.dest"[^>]*>', page)
    assert inputs
    for tag in inputs:
        pattern = re.search(r'pattern="([^"]*)"', tag).group(1)
        pattern = html.unescape(pattern)
        for value in ("1233456", '"1233456"', "'1233456'"):
            assert re.fullmatch(pattern, value), (pattern, value)
        assert not re.fullmatch(pattern, "12a")
        assert 'title="Nur Ziffern erlaubt."' in tag
