"""Migration of configuration files to the current version.

A configuration of version 1 is converted to version 2. Values of
secret parameters (e.g. tokens) are moved to the secrets file and
replaced by '!secret' references.
"""

import datetime
import os
import re
import shutil
from pathlib import Path
from typing import Any, Union

import yaml
from pydantic import SecretStr

from . import config, registry


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def _secret_fields(cls: Any) -> list[str]:
    return [
        name
        for name, field in cls.Params.model_fields.items()
        if field.annotation is SecretStr
    ]


def _extract_secrets(
    entries: list[dict[str, Any]],
    plugins: registry.Registry,
    secrets: dict[str, Any],
) -> list[str]:
    """Move secret params of the entries to 'secrets'.

    Returns the names of the added secrets.
    """
    added = []
    for entry in entries:
        cls = plugins.get(entry["type"])
        params = entry.get("params") or {}
        for field in _secret_fields(cls):
            value = params.get(field)
            if value is None or isinstance(value, config.SecretRef):
                continue
            name = base = f"{_slug(entry['name'])}_{field}"
            count = 1
            while name in secrets and secrets[name] != value:
                count += 1
                name = f"{base}_{count}"
            if name not in secrets:
                secrets[name] = value
                added.append(name)
            params[field] = config.SecretRef(name)
    return added


def migrate(
    path: Union[str, Path],
    secrets_path: Union[str, Path, None] = None,
) -> list[str]:
    """Convert a configuration file to the current version.

    Returns messages describing what was done.
    Raises ConfigError if the configuration is invalid.
    """
    path = Path(path)
    secrets_path = (
        Path(secrets_path)
        if secrets_path is not None
        else path.parent / config.SECRETS_FILE
    )

    # the configuration must be valid, otherwise it cannot be converted
    cfg = config.load(path, secrets_path if secrets_path.exists() else None)
    if cfg.version == config.CONFIG_VERSION:
        return [f"{path}: already version {config.CONFIG_VERSION}"]

    raw = config.read_yaml(path, config.ConfigLoader)
    converted, _ = config.convert_v1(raw)
    for route in converted["routes"]:
        for action in route["actions"]:
            if action["params"] is None:
                del action["params"]

    secrets: dict[str, Any] = {}
    if secrets_path.exists():
        secrets, _ = config.load_secrets(secrets_path)
    added = _extract_secrets(
        converted["producers"], registry.producers, secrets
    )
    added += _extract_secrets(
        converted["consumers"], registry.consumers, secrets
    )

    # validate the result before writing anything
    config.validate(converted, secrets, f"secrets file '{secrets_path}'")

    now = datetime.datetime.now()
    timestamp = now.strftime("%Y%m%d%H%M%S")
    backup = path.with_name(f"{path.name}.{timestamp}.bak")
    shutil.copy2(path, backup)

    messages = [f"Backup of the original file: {backup}"]
    if added:
        text = yaml.safe_dump(secrets, sort_keys=False, allow_unicode=True)
        # new secrets file: owner of the configuration, mode 600
        like = secrets_path if secrets_path.exists() else None
        config.write_file(secrets_path, text, like)
        if like is None:
            os.chmod(secrets_path, 0o600)
            st = path.stat()
            if hasattr(os, "chown") and os.geteuid() == 0:
                os.chown(secrets_path, st.st_uid, st.st_gid)
        messages.append(
            f"Secrets moved to {secrets_path}: {', '.join(added)}"
        )

    header = (
        f"# Converted from version {cfg.version} by "
        f"'firestation-gw --migrate-config' on "
        f"{now:%Y-%m-%d %H:%M:%S}.\n"
        f"# Comments of the original file are in the backup: "
        f"{backup.name}\n"
    )
    text = header + config.dump_yaml(converted)
    config.write_file(path, text, path)
    messages.append(
        f"{path}: converted to version {config.CONFIG_VERSION}"
    )
    return messages
