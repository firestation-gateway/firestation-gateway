"""TLS certificate of the web front-end.

Without a given certificate, a self-signed one is created on the first
start (with the openssl command), so the front-end always uses HTTPS.
"""

import os
import socket
import subprocess
from pathlib import Path

CERT_FILE = "web-cert.pem"
KEY_FILE = "web-key.pem"
# validity of a generated certificate in days
CERT_DAYS = 3650


class CertificateError(Exception):
    """The certificate could not be created."""


def ensure_certificate(cert: Path, key: Path) -> bool:
    """Create a self-signed certificate if cert or key do not exist.

    Returns True if a new certificate was created.
    """
    if cert.exists() and key.exists():
        return False
    hostname = socket.gethostname()
    names = sorted({hostname, f"{hostname}.local", "localhost"})
    san = ",".join(f"DNS:{name}" for name in names) + ",IP:127.0.0.1"
    try:
        result = subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-nodes",
                "-newkey",
                "rsa:2048",
                "-days",
                str(CERT_DAYS),
                "-keyout",
                str(key),
                "-out",
                str(cert),
                "-subj",
                f"/O=Firestation-Gateway/CN={hostname}",
                "-addext",
                f"subjectAltName={san}",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise CertificateError(
            f"openssl could not be executed ({e}). Install it "
            "(apt install openssl) or give --cert and --key."
        ) from e
    if result.returncode != 0:
        raise CertificateError(
            f"Creating the certificate failed: {result.stderr.strip()}"
        )
    os.chmod(key, 0o600)
    return True
