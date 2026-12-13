"""Command line of the web front-end: firestation-gw-web."""

import socket
import sys
from pathlib import Path

import click

from ..status import STATUS_FILE
from .auth import WebConfig
from .tls import (
    CERT_FILE,
    KEY_FILE,
    CertificateError,
    ensure_certificate,
)

WEB_CONFIG_FILE = "web.yaml"
# status file of the gateway with systemd (RuntimeDirectory of its unit)
SYSTEMD_STATUS_FILE = Path("/run/firestation-gateway") / STATUS_FILE


def default_status_path(config_path: Path) -> Path:
    if SYSTEMD_STATUS_FILE.parent.is_dir():
        return SYSTEMD_STATUS_FILE
    return config_path.parent / STATUS_FILE


@click.command()
@click.option(
    "--config",
    default="config.yaml",
    help="Configuration file of the gateway",
)
@click.option(
    "--web-config",
    default=None,
    help="Configuration file of the web front-end "
    "(default: web.yaml next to the configuration file)",
)
@click.option(
    "--status-file",
    default=None,
    help="Status file of the gateway (default: "
    f"{SYSTEMD_STATUS_FILE} or next to the configuration file)",
)
@click.option(
    "--service",
    default="firestation-gateway.service",
    help="systemd service of the gateway (for the log)",
)
@click.option("--host", default="0.0.0.0", help="Address to listen on")
@click.option("--port", default=8080, help="Port to listen on")
@click.option(
    "--cert",
    default=None,
    help=f"TLS certificate file (PEM, default: {CERT_FILE} next to the "
    "configuration file, created if missing)",
)
@click.option(
    "--key",
    default=None,
    help=f"TLS key file (PEM, default: {KEY_FILE} next to the "
    "configuration file, created if missing)",
)
@click.option(
    "--http",
    "plain_http",
    is_flag=True,
    help="Use plain HTTP instead of HTTPS (only for testing, the password "
    "is sent unencrypted)",
)
@click.option(
    "--set-password",
    is_flag=True,
    help="Set the admin password and exit (read from the terminal or "
    "stdin)",
)
def main(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    config,
    web_config,
    status_file,
    service,
    host,
    port,
    cert,
    key,
    plain_http,
    set_password,
):
    config_path = Path(config).absolute()
    web_config_path = (
        Path(web_config)
        if web_config
        else config_path.parent / WEB_CONFIG_FILE
    )

    if set_password:
        password = click.prompt(
            "Neues Passwort",
            hide_input=True,
            confirmation_prompt="Passwort wiederholen",
        )
        try:
            WebConfig(web_config_path).set_password(password)
        except ValueError as e:
            click.echo(str(e), err=True)
            sys.exit(1)
        click.echo(f"Passwort gespeichert in {web_config_path}")
        sys.exit(0)

    if bool(cert) != bool(key):
        click.echo("--cert and --key must be given together", err=True)
        sys.exit(1)
    if plain_http:
        cert = key = None
    else:
        if not cert:
            cert = config_path.parent / CERT_FILE
            key = config_path.parent / KEY_FILE
            try:
                if ensure_certificate(Path(cert), Path(key)):
                    click.echo(f"Self-signed certificate created: {cert}")
            except CertificateError as e:
                click.echo(str(e), err=True)
                sys.exit(1)
        cert, key = str(cert), str(key)

    # imported here: not needed for --set-password
    import uvicorn  # pylint: disable=import-outside-toplevel

    from .app import WebSettings, create_app  # pylint: disable=C0415

    settings = WebSettings(
        config_path=config_path,
        status_path=(
            Path(status_file)
            if status_file
            else default_status_path(config_path)
        ),
        web_config_path=web_config_path,
        service=service,
        https=not plain_http,
    )
    try:
        app = create_app(settings)
    except RuntimeError as e:
        click.echo(str(e), err=True)
        sys.exit(1)
    if plain_http:
        click.echo(
            "Warning: plain HTTP, the password is sent unencrypted "
            "(only use for testing).",
            err=True,
        )
    scheme = "http" if plain_http else "https"
    click.echo(f"Web front-end: {scheme}://{socket.gethostname()}:{port}")
    uvicorn.run(
        app,
        host=host,
        port=port,
        ssl_certfile=cert,
        ssl_keyfile=key,
        log_level="info",
    )


if __name__ == "__main__":
    main()  # pylint: disable=no-value-for-parameter
