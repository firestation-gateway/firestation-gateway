import json
import logging
import sys
import time
from pathlib import Path

import click

import firestation_gateway

from . import config as gw_config
from . import migrate
from . import registry
from .router import Router

CONFIG_EXAMPLE_FILE = "config.example.yaml"


def setup_logging(level=logging.INFO):
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s|%(threadName)s] %(message)s",
    )


@click.command()
# @click.option("--start", help="Start Firestation-Gateway", is_flag=True)
@click.option(
    "--config", help="Specify a configuration file", default="config.yaml"
)
@click.option(
    "--secrets",
    help="Specify the secrets file "
    "(default: secrets.yaml next to the configuration file)",
    default=None,
)
@click.option(
    "--generate-config",
    help="Output a example configuration file",
    is_flag=True,
)
@click.option(
    "--check-config",
    help="Validate the configuration file and exit",
    is_flag=True,
)
@click.option(
    "--migrate-config",
    help="Convert the configuration file to the current version and exit",
    is_flag=True,
)
@click.option(
    "--schema",
    "print_schema",
    help="Output the JSON schema of all plugin types",
    is_flag=True,
)
def main(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    config,
    secrets,
    generate_config,
    check_config,
    migrate_config,
    print_schema,
):
    if generate_config:
        # Output config example and exits
        script_path = Path(__file__)
        script_dir = script_path.parent
        data_file = script_dir / CONFIG_EXAMPLE_FILE
        with open(data_file, "r", encoding="utf-8") as f:
            print(f.read())
        sys.exit(0)

    if print_schema:
        click.echo(json.dumps(registry.schema(), indent=2))
        sys.exit(0)

    if migrate_config:
        try:
            messages = migrate.migrate(config, secrets)
        except gw_config.ConfigError as e:
            click.echo(f"{config}: invalid, fix the errors first:", err=True)
            for error in e.errors:
                click.echo(f"  {error}", err=True)
            sys.exit(1)
        for message in messages:
            click.echo(message)
        sys.exit(0)

    if check_config:
        try:
            gw_cfg = gw_config.load(config, secrets)
        except gw_config.ConfigError as e:
            for error in e.errors:
                click.echo(error, err=True)
            sys.exit(1)
        for warning in gw_cfg.warnings:
            click.echo(f"Warning: {warning}", err=True)
        click.echo(f"{config}: OK")
        sys.exit(0)

    setup_logging()
    logging.info(
        "Start Firestation-Gateway v%s", firestation_gateway.__version__
    )
    logging.debug("Use config: %s", config)
    try:
        gw_cfg = gw_config.load(config, secrets)
    except gw_config.ConfigError as e:
        logging.error("Invalid configuration '%s':", config)
        for error in e.errors:
            logging.error("  %s", error)
        sys.exit(1)
    for warning in gw_cfg.warnings:
        logging.warning(warning)

    if gw_cfg.version < gw_config.CONFIG_VERSION:
        logging.warning(
            "Configuration format v%d is deprecated, convert it with: "
            "firestation-gw --migrate-config --config %s",
            gw_cfg.version,
            config,
        )

    consumers = [spec.create() for spec in gw_cfg.consumers]
    router = Router(gw_cfg.routes, {c.name: c for c in consumers})
    producers = [
        spec.create(publish=router.publish) for spec in gw_cfg.producers
    ]

    # Start Threads
    for p in producers:
        p.start()
    for c in consumers:
        c.start()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        logging.info("KeyboardInt...")

    # Stop Threads
    for p in producers:
        p.stop()
        p.join()
    for c in consumers:
        c.stop()
        c.join()


if __name__ == "__main__":
    main()  # pylint: disable=no-value-for-parameter
