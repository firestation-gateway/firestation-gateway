import shutil
import socket
import ssl
import stat
import subprocess
import sys
import time
import urllib.request

import pytest

pytest.importorskip("fastapi")

from firestation_gateway.web import auth, tls  # noqa: E402

needs_openssl = pytest.mark.skipif(
    shutil.which("openssl") is None, reason="openssl not installed"
)


@needs_openssl
def test_certificate_is_created_once(tmp_path):
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"

    assert tls.ensure_certificate(cert, key) is True
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    text = subprocess.run(
        ["openssl", "x509", "-in", str(cert), "-noout", "-text"],
        capture_output=True, text=True, check=True,
    ).stdout
    assert f"DNS:{socket.gethostname()}" in text
    assert "DNS:localhost" in text

    before = cert.read_bytes()
    assert tls.ensure_certificate(cert, key) is False
    assert cert.read_bytes() == before


def test_missing_openssl(tmp_path, monkeypatch):
    def run(*args, **kwargs):
        raise FileNotFoundError("openssl")

    monkeypatch.setattr(tls.subprocess, "run", run)
    with pytest.raises(tls.CertificateError, match="apt install openssl"):
        tls.ensure_certificate(tmp_path / "c.pem", tmp_path / "k.pem")


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(url, timeout=10.0):
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    deadline = time.monotonic() + timeout
    while True:
        try:
            with urllib.request.urlopen(url, context=context, timeout=2) as r:
                return r.status, r.read().decode()
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.2)


def _start(tmp_path, *args):
    auth.WebConfig(tmp_path / "web.yaml").set_password("geheim123")
    port = _free_port()
    proc = subprocess.Popen(
        [
            sys.executable, "-m", "firestation_gateway.web.cli",
            "--config", str(tmp_path / "config.yaml"),
            "--host", "127.0.0.1", "--port", str(port), *args,
        ],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    return proc, port


@needs_openssl
def test_https_is_default(tmp_path):
    proc, port = _start(tmp_path)
    try:
        status, page = _get(f"https://127.0.0.1:{port}/login")
        assert status == 200
        assert "Anmelden" in page
        assert (tmp_path / tls.CERT_FILE).exists()
    finally:
        proc.terminate()
        output = proc.communicate(timeout=10)[0]
    assert f"Self-signed certificate created" in output
    assert f"https://" in output


def test_plain_http_only_explicit(tmp_path):
    proc, port = _start(tmp_path, "--http")
    try:
        status, _ = _get(f"http://127.0.0.1:{port}/login")
        assert status == 200
        assert not (tmp_path / tls.CERT_FILE).exists()
    finally:
        proc.terminate()
        output = proc.communicate(timeout=10)[0]
    assert "plain HTTP" in output
