import re
import shutil
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

import firestation_gateway  # noqa: E402
from firestation_gateway import core  # noqa: E402
from firestation_gateway.web import app as web_app  # noqa: E402
from firestation_gateway.web import auth, config_pages, configstore  # noqa: E402

EXAMPLE_FILE = (
    Path(firestation_gateway.__file__).parent / core.CONFIG_EXAMPLE_FILE
)
V1_FILE = Path(__file__).parent / "data" / "config_v1.yaml"
PASSWORD = "geheim123"


@pytest.fixture(autouse=True)
def no_systemd(monkeypatch):
    def run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, "0\n", "")

    monkeypatch.setattr(configstore.subprocess, "run", run)


def _example_with_secrets():
    """Example config with the tokens moved to secrets."""
    text = EXAMPLE_FILE.read_text(encoding="utf-8")
    text = text.replace('token: "XYZ"', "token: !secret tc_token")
    return text.replace('token: "ABC"', "token: !secret connect_token")


@pytest.fixture
def config_file(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(_example_with_secrets(), encoding="utf-8")
    (tmp_path / "secrets.yaml").write_text(
        "tc_token: XYZ\nconnect_token: ABC\n", encoding="utf-8"
    )
    (tmp_path / "secrets.yaml").chmod(0o600)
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


def _tokens(client):
    page = client.get("/config/yaml").text
    return {
        "csrf": re.search(r'name="csrf" value="([^"]+)"', page).group(1),
        "revision": re.search(r'name="revision" value="([^"]+)"', page).group(1),
    }


def test_yaml_view(client, config_file):
    page = client.get("/config/yaml").text
    assert "token: !secret tc_token" in page
    assert "readonly" not in page
    assert "Nur prüfen" in page


def test_yaml_check_and_save(client, config_file):
    text = "# Mein Kommentar\n" + config_file.read_text(encoding="utf-8")
    before = config_file.read_text(encoding="utf-8")

    page = client.post(
        "/config/yaml", data={**_tokens(client), "text": text, "action": "check"}
    ).text
    assert "Die Konfiguration ist gültig" in page
    assert config_file.read_text(encoding="utf-8") == before

    response = client.post(
        "/config/yaml",
        data={**_tokens(client), "text": text.replace("\n", "\r\n"), "action": "save"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert config_file.read_text(encoding="utf-8") == text  # comments kept


def test_yaml_invalid(client, config_file):
    before = config_file.read_text(encoding="utf-8")
    page = client.post(
        "/config/yaml",
        data={**_tokens(client), "text": before.replace("type: genius", "type: genus"), "action": "save"},
    ).text
    assert "Nicht gespeichert" in page
    assert "unknown producer type" in page
    assert "type: genus" in page  # text kept for correction
    assert config_file.read_text(encoding="utf-8") == before


def test_yaml_conflict_keeps_old_revision(client, config_file):
    tokens = _tokens(client)
    config_file.write_text(
        config_file.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8"
    )
    text = _example_with_secrets()
    page = client.post(
        "/config/yaml", data={**tokens, "text": text, "action": "save"}
    ).text
    assert "zwischenzeitlich geändert" in page
    assert f'value="{tokens["revision"]}"' in page
    assert config_file.read_text(encoding="utf-8").endswith("# edited\n")


def test_plain_secrets_are_masked_and_not_editable(client, config_file):
    shutil.copy(EXAMPLE_FILE, config_file)
    page = client.get("/config/yaml").text
    assert "XYZ" not in page and "ABC" not in page
    assert "token: &#39;********&#39;" in page or "token: '********'" in page
    assert "readonly" in page
    # saving is refused
    response = client.post(
        "/config/yaml",
        data={**_tokens(client), "text": "x", "action": "save"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert config_file.read_text(encoding="utf-8") == EXAMPLE_FILE.read_text(
        encoding="utf-8"
    )


def test_upload(client, config_file):
    text = "# hochgeladen\n" + V1_FILE.read_text(encoding="utf-8")
    page = client.post(
        "/config/upload",
        data={**_tokens(client), "action": "check"},
        files={"file": ("config.yaml", text.encode(), "text/yaml")},
    ).text
    assert "Die Konfiguration ist gültig" in page

    response = client.post(
        "/config/upload",
        data={**_tokens(client), "action": "save"},
        files={"file": ("config.yaml", text.encode(), "text/yaml")},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert config_file.read_text(encoding="utf-8") == text
    assert len(list((config_file.parent / "backups").iterdir())) == 1


def test_upload_errors(client, monkeypatch):
    page = client.post(
        "/config/upload",
        data={**_tokens(client), "action": "save"},
        files={"file": ("x.bin", b"\xff\xfe\x00", "application/octet-stream")},
    ).text
    assert "keine Textdatei" in page

    monkeypatch.setattr(config_pages, "MAX_UPLOAD_SIZE", 10)
    page = client.post(
        "/config/upload",
        data={**_tokens(client), "action": "save"},
        files={"file": ("config.yaml", b"x" * 11, "text/yaml")},
    ).text
    assert "zu groß" in page


def test_download(client, config_file):
    response = client.get("/config/download")
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    assert response.content == config_file.read_bytes()


def test_help(client):
    page = client.get("/help").text
    assert '<h2 id="empfänger-typen"' in page
    assert "<table>" in page
    assert "<code>tetracontrol</code>" in page
