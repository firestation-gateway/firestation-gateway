"""Reading and saving the configuration in the web front-end.

Every change is validated completely before it is saved, so the files
are never invalid. Before writing, a backup of the current files is
created. After saving, the gateway is told to reload (SIGHUP).

A change is only saved if the files were not changed in between (e.g. by
editing them on the console): the 'revision' (hash of the configuration
and the secrets file) read with the configuration must still match.
"""

import copy
import dataclasses
import datetime
import hashlib
import json
import os
import signal
import subprocess
from pathlib import Path
from typing import Any, Optional

import yaml

from .. import config

BACKUP_DIR = "backups"
# number of backups kept per file
BACKUP_COUNT = 10
# keys of the configuration in the order they are written
TOP_LEVEL_KEYS = ("version", "producers", "consumers", "routes")
ROUTE_KEYS = ("producer", "event", "enabled", "description", "actions")


def is_gateway_cmdline(cmdline: bytes) -> bool:
    """Is this /proc/<pid>/cmdline the gateway (firestation-gw)?"""
    args = [arg.decode(errors="replace") for arg in cmdline.split(b"\0")]
    # the script itself or as argument of the interpreter
    return any(Path(arg).name == "firestation-gw" for arg in args[:2])


class ConflictError(Exception):
    """The files were changed since they were read."""


@dataclasses.dataclass
class Snapshot:
    """Configuration as read from the files."""

    # configuration (version 2), secrets as config.SecretRef
    raw: dict[str, Any]
    secrets: dict[str, Any]
    revision: str
    # version of the file (1: converted on load)
    version: int


@dataclasses.dataclass
class Backup:
    name: str
    path: Path
    time: datetime.datetime


def _ordered(entry: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    """Entry with the given keys first (in this order), then the others."""
    result = {key: entry[key] for key in keys if key in entry}
    result.update({k: v for k, v in entry.items() if k not in result})
    return result


def _empty_config() -> dict[str, Any]:
    return {
        "version": config.CONFIG_VERSION,
        "producers": [],
        "consumers": [],
        "routes": [],
    }


class ConfigStore:
    """Configuration and secrets file of the gateway."""

    def __init__(
        self,
        config_path: Path,
        secrets_path: Optional[Path] = None,
        service: str = "firestation-gateway.service",
        status_path: Optional[Path] = None,
    ) -> None:
        self.config_path = config_path
        self.secrets_path = secrets_path or (
            config_path.parent / config.SECRETS_FILE
        )
        self.service = service
        self.status_path = status_path
        self.backup_dir = config_path.parent / BACKUP_DIR

    # --- reading ---

    def revision(self) -> str:
        digest = hashlib.sha256()
        for path in (self.config_path, self.secrets_path):
            digest.update(path.read_bytes() if path.exists() else b"-")
            digest.update(b"\0")
        return digest.hexdigest()

    def load(self) -> Snapshot:
        """Read the configuration (version 1 is converted to version 2).

        Raises ConfigError if a file cannot be read.
        """
        revision = self.revision()
        version = config.CONFIG_VERSION
        if self.config_path.exists():
            raw = config.read_yaml(self.config_path, config.ConfigLoader)
            raw = raw or _empty_config()
            if not isinstance(raw, dict):
                raise config.ConfigError(
                    [f"{self.config_path}: not a configuration"]
                )
            if raw.get("version", 1) == 1:
                version = 1
                raw, _ = config.convert_v1(raw)
        else:
            raw = _empty_config()
        for key in ("producers", "consumers", "routes"):
            raw.setdefault(key, [])
        secrets: dict[str, Any] = {}
        if self.secrets_path.exists():
            secrets, _ = config.load_secrets(self.secrets_path)
        return Snapshot(raw, secrets, revision, version)

    def validate(
        self, raw: dict[str, Any], secrets: dict[str, Any]
    ) -> config.GatewayConfig:
        """Validate a configuration. Raises ConfigError."""
        return config.validate(
            copy.deepcopy(raw),
            secrets,
            f"secrets file '{self.secrets_path}'",
        )

    # --- saving ---

    def save(
        self,
        raw: dict[str, Any],
        revision: str,
        secrets: Optional[dict[str, Any]] = None,
    ) -> str:
        """Validate and save the configuration (and secrets if given).

        Returns a message about the reload of the gateway.
        Raises ConflictError or ConfigError, nothing is written then.
        """
        if revision != self.revision():
            raise ConflictError()
        current_secrets = (
            config.load_secrets(self.secrets_path)[0]
            if self.secrets_path.exists()
            else {}
        )
        self.validate(raw, current_secrets if secrets is None else secrets)

        ordered = {key: raw[key] for key in TOP_LEVEL_KEYS if key in raw}
        ordered["version"] = config.CONFIG_VERSION
        ordered["routes"] = [
            _ordered(route, ROUTE_KEYS) for route in raw.get("routes", [])
        ]
        self._backup(self.config_path)
        config.write_file(
            self.config_path,
            config.dump_yaml(ordered),
            self.config_path if self.config_path.exists() else None,
        )
        if secrets is not None:
            self.write_secrets(secrets)
        return self.reload_gateway()

    def check_text(self, text: str) -> config.GatewayConfig:
        """Validate a configuration given as YAML text (version 1 or 2).

        Raises ConfigError.
        """
        try:
            raw = yaml.load(text, Loader=config.ConfigLoader)
        except yaml.YAMLError as e:
            raise config.ConfigError([f"Kein gültiges YAML: {e}"]) from e
        secrets = (
            config.load_secrets(self.secrets_path)[0]
            if self.secrets_path.exists()
            else {}
        )
        return config.validate(
            raw, secrets, f"secrets file '{self.secrets_path}'"
        )

    def save_text(self, text: str, revision: str) -> str:
        """Validate and save a configuration given as YAML text.

        The text is written unchanged (with its comments). Returns a
        message about the reload. Raises ConflictError or ConfigError.
        """
        if revision != self.revision():
            raise ConflictError()
        self.check_text(text)
        if not text.endswith("\n"):
            text += "\n"
        self._backup(self.config_path)
        config.write_file(
            self.config_path,
            text,
            self.config_path if self.config_path.exists() else None,
        )
        return self.reload_gateway()

    def write_secrets(self, secrets: dict[str, Any]) -> None:
        """Write the secrets file, only readable by the owner."""
        self._backup(self.secrets_path)
        config.write_file(
            self.secrets_path,
            config.dump_yaml(secrets) if secrets else "{}\n",
            None,
        )
        os.chmod(self.secrets_path, 0o600)

    # --- backups ---

    def _backup(self, path: Path) -> None:
        if not path.exists():
            return
        self.backup_dir.mkdir(mode=0o700, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        target = self.backup_dir / f"{path.stem}-{stamp}{path.suffix}"
        target.write_bytes(path.read_bytes())
        os.chmod(target, 0o600)
        backups = sorted(self.backup_dir.glob(f"{path.stem}-*{path.suffix}"))
        for old in backups[:-BACKUP_COUNT]:
            old.unlink()

    def backups(self) -> list[Backup]:
        """Backups of the configuration, newest first."""
        stem, suffix = self.config_path.stem, self.config_path.suffix
        result = []
        for path in self.backup_dir.glob(f"{stem}-*{suffix}"):
            stamp = path.name[len(stem) + 1 : -len(suffix) or None]
            try:
                time = datetime.datetime.strptime(stamp, "%Y%m%d-%H%M%S-%f")
            except ValueError:
                continue
            result.append(Backup(path.name, path, time))
        return sorted(result, key=lambda b: b.time, reverse=True)

    def restore(self, name: str, revision: str) -> str:
        """Restore a backup of the configuration (validated like a save)."""
        backup = next((b for b in self.backups() if b.name == name), None)
        if backup is None:
            raise config.ConfigError([f"Sicherung '{name}' nicht gefunden"])
        raw = config.read_yaml(backup.path, config.ConfigLoader) or {}
        if raw.get("version", 1) == 1:
            raw, _ = config.convert_v1(raw)
        return self.save(raw, revision)

    # --- reload ---

    def _gateway_pid(self) -> Optional[int]:
        try:
            result = subprocess.run(
                [
                    "systemctl",
                    "show",
                    "--property",
                    "MainPID",
                    "--value",
                    self.service,
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            pid = int(result.stdout.strip() or 0)
            if pid > 0:
                return pid
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        # without systemd: the pid from the status file, if it is the
        # gateway process
        if self.status_path is None:
            return None
        try:
            pid = int(json.loads(self.status_path.read_text())["pid"])
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return pid if is_gateway_cmdline(cmdline) else None

    def reload_gateway(self) -> str:
        """Tell the gateway to reload. Returns a message for the user."""
        pid = self._gateway_pid()
        if pid is None:
            return (
                "Gespeichert. Das Gateway läuft nicht, die Konfiguration "
                "wird beim nächsten Start verwendet."
            )
        try:
            os.kill(pid, signal.SIGHUP)
        except OSError as e:
            return f"Gespeichert, aber das Neuladen ist fehlgeschlagen: {e}"
        return "Gespeichert, das Gateway lädt die Konfiguration neu."
