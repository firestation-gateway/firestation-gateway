"""Loading and validation of the configuration file.

The whole configuration is validated before any plugin is created, and
all errors are collected, so the user can fix them in one go.

Configuration format (version 2):

    version: 2
    producers:
      - {name: RWM, type: genius, params: {line: 22}}
    consumers:
      - {name: Tetracontrol, type: tetracontrol, params: {...}}
    routes:
      - producer: RWM
        event: alarm
        actions:
          - consumer: Tetracontrol
            params: {type: callout, dest: "1234567", text: "F-RWM"}

The old format (version 1, without 'version' key) defines the actions
per consumer in its 'events' section. It is converted on load.

Secrets like tokens can be stored in a separate file 'secrets.yaml'
next to the configuration and referenced with the tag '!secret':

    params:
      token: !secret tetracontrol_token
"""

import dataclasses
import os
import shutil
import stat
import tempfile
from pathlib import Path
from typing import Any, Literal, Optional, Union

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import registry
from .plugin import Plugin, PluginParams
from .router import Route, RouteAction

CONFIG_VERSION = 2
# default file name of the secrets, in the directory of the configuration
SECRETS_FILE = "secrets.yaml"


class ConfigError(Exception):
    """Invalid configuration, contains a list of error messages."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("\n".join(errors))
        self.errors = errors


@dataclasses.dataclass(frozen=True)
class SecretRef:
    """Reference to a secret, written as '!secret <name>' in YAML."""

    name: str


class ConfigLoader(yaml.SafeLoader):  # pylint: disable=too-many-ancestors
    """YAML loader supporting the '!secret' tag."""


ConfigLoader.add_constructor(
    "!secret",
    lambda loader, node: SecretRef(loader.construct_scalar(node)),
)


class ConfigDumper(yaml.SafeDumper):  # pylint: disable=too-many-ancestors
    """YAML dumper writing SecretRef as '!secret' tag."""

    def choose_scalar_style(self):
        # write "!secret name" instead of "!secret 'name'"
        if self.event.tag == "!secret":
            if self.analysis is None:
                self.analysis = self.analyze_scalar(self.event.value)
            if not self.flow_level and self.analysis.allow_block_plain:
                return ""
        return super().choose_scalar_style()


ConfigDumper.add_representer(
    SecretRef,
    lambda dumper, ref: dumper.represent_scalar("!secret", ref.name),
)


def dump_yaml(data: Any) -> str:
    """Dump a configuration as YAML, with '!secret' references."""
    return yaml.dump(
        data, Dumper=ConfigDumper, sort_keys=False, allow_unicode=True
    )


def write_file(path: Path, text: str, like: Optional[Path]) -> None:
    """Write a file atomically.

    The mode and owner are taken from 'like' (if given), otherwise the
    file is only readable by the owner.
    """
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        if like is not None and like.exists():
            shutil.copymode(like, tmp)
            st = like.stat()
            if hasattr(os, "chown") and os.geteuid() == 0:
                os.chown(tmp, st.st_uid, st.st_gid)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _PluginEntry(_Model):
    name: str = Field(min_length=1)
    type: str
    params: Optional[dict[str, Any]] = None


class _ActionEntry(_Model):
    consumer: str
    params: Optional[dict[str, Any]] = None


class _RouteEntry(_Model):
    producer: str
    event: str
    enabled: bool = True
    description: str = ""
    actions: list[_ActionEntry] = Field(min_length=1)


class _ConfigFile(_Model):
    version: Literal[2]
    producers: list[_PluginEntry] = Field(default_factory=list)
    consumers: list[_PluginEntry] = Field(default_factory=list)
    routes: list[_RouteEntry] = Field(default_factory=list)


class _PluginEntryV1(_PluginEntry):
    events: Optional[dict[str, Any]] = None


class _ConfigFileV1(_Model):
    version: Optional[Literal[1]] = None
    producers: list[_PluginEntryV1] = Field(default_factory=list)
    consumers: list[_PluginEntryV1] = Field(default_factory=list)


@dataclasses.dataclass
class PluginSpec:
    """Validated configuration of one plugin instance."""

    cls: type[Plugin]
    name: str
    params: PluginParams

    def create(self, **kwargs: Any) -> Plugin:
        return self.cls(name=self.name, params=self.params, **kwargs)


@dataclasses.dataclass
class GatewayConfig:
    """Validated configuration of the gateway."""

    producers: list[PluginSpec]
    consumers: list[PluginSpec]
    routes: list[Route]
    # version of the loaded file (1: converted on load)
    version: int = CONFIG_VERSION
    warnings: list[str] = dataclasses.field(default_factory=list)


def _format_errors(prefix: str, error: ValidationError) -> list[str]:
    messages = []
    for err in error.errors():
        loc = ".".join(str(part) for part in err["loc"])
        location = f"{prefix}.{loc}" if loc else prefix
        messages.append(f"{location}: {err['msg']}")
    return messages


def convert_v1(raw: Any) -> tuple[dict[str, Any], dict[str, str]]:
    """Convert a configuration of version 1 to version 2.

    Returns the converted configuration and a mapping of the locations of
    the route actions to the locations in the original file (for error
    messages). Raises ConfigError if the file cannot be converted.
    """
    try:
        cfg = _ConfigFileV1.model_validate(raw or {})
    except ValidationError as e:
        raise ConfigError(_format_errors("config", e)) from e

    # event names of v1 ("<producer>_<event>") of all producers
    v1_events: dict[str, tuple[str, str]] = {}
    unknown_types = []
    for entry in cfg.producers:
        cls = registry.producers.get(entry.type)
        if cls is None:
            # reported by validate(), accept all events of this producer
            unknown_types.append(entry.name)
            continue
        for event in cls.events:
            v1_events[f"{entry.name}_{event}"] = (entry.name, event)

    errors = []
    routes: dict[tuple[str, str], list[dict[str, Any]]] = {}
    locations: dict[str, str] = {}
    for i, entry in enumerate(cfg.consumers):
        for event_name, action in (entry.events or {}).items():
            location = f"consumers[{i}] '{entry.name}'.events.{event_name}"
            key = v1_events.get(event_name)
            if key is None:
                for name in unknown_types:
                    if event_name.startswith(f"{name}_"):
                        key = (name, event_name[len(name) + 1 :])
            if key is None:
                available = ", ".join(sorted(v1_events))
                errors.append(
                    f"{location}: event is not emitted by any producer "
                    f"(available: {available})"
                )
                continue
            actions = routes.setdefault(key, [])
            route_location = _route_location(list(routes).index(key), *key)
            locations[f"{route_location}.actions[{len(actions)}]"] = location
            actions.append({"consumer": entry.name, "params": action})
    if errors:
        raise ConfigError(errors)

    converted = {
        "version": CONFIG_VERSION,
        "producers": [
            entry.model_dump(include={"name", "type", "params"})
            for entry in cfg.producers
        ],
        "consumers": [
            entry.model_dump(include={"name", "type", "params"})
            for entry in cfg.consumers
        ],
        "routes": [
            {"producer": producer, "event": event, "actions": actions}
            for (producer, event), actions in routes.items()
        ],
    }
    return converted, locations


def _route_location(index: int, producer: str, event: str) -> str:
    return f"routes[{index}] '{producer}.{event}'"


def _validate_plugins(
    errors: list[str],
    kind: str,
    entries: list[_PluginEntry],
    plugins: registry.Registry,
    names: set[str],
    resources: dict[str, list[tuple[str, str]]],
) -> dict[str, PluginSpec]:
    """Validate the plugin entries of one kind.

    Adds the resources of each plugin (e.g. GPIO lines, see
    Plugin.resources()) to 'resources': resource -> [(location, user)].
    """
    specs = {}
    for i, entry in enumerate(entries):
        prefix = f"{kind}s[{i}] '{entry.name}'"
        if entry.name in names:
            errors.append(f"{prefix}: name is used more than once")
        names.add(entry.name)

        cls = plugins.get(entry.type)
        if cls is None:
            errors.append(
                f"{prefix}.type: unknown {kind} type '{entry.type}' "
                f"(available: {', '.join(plugins.types())})"
            )
            continue
        try:
            params = cls.Params.model_validate(entry.params or {})
        except ValidationError as e:
            errors.extend(_format_errors(f"{prefix}.params", e))
            continue
        for resource in cls.resources(params):
            resources.setdefault(resource, []).append(
                (f"{prefix}.params", f"{kind} '{entry.name}'")
            )
        specs[entry.name] = PluginSpec(cls, entry.name, params)
    return specs


def _validate_resources(
    errors: list[str], resources: dict[str, list[tuple[str, str]]]
) -> None:
    """Report resources used by more than one plugin.

    The second plugin could not open the resource (e.g. "Device or
    resource busy" for a GPIO line), the gateway would not start. One
    message names all users, at the location of the first one.
    """
    for resource, users in resources.items():
        if len(users) > 1:
            errors.append(
                f"{users[0][0]}: {resource} is used by more than one "
                f"plugin: {', '.join(user for _, user in users)}"
            )


def _validate_routes(
    errors: list[str],
    entries: list[_RouteEntry],
    producers: dict[str, PluginSpec],
    consumers: dict[str, PluginSpec],
    declared: dict[str, set[str]],
    locations: dict[str, str],
) -> list[Route]:
    # 'declared' contains the names of invalid plugins, too: their errors
    # are reported already, so routes using them are skipped silently
    routes = []
    for i, entry in enumerate(entries):
        prefix = _route_location(i, entry.producer, entry.event)
        valid = True

        producer = producers.get(entry.producer)
        if producer is None:
            valid = False
            if entry.producer not in declared["producer"]:
                errors.append(
                    f"{prefix}.producer: unknown producer "
                    f"'{entry.producer}' (available: {', '.join(producers)})"
                )
        elif entry.event not in producer.cls.events:
            valid = False
            errors.append(
                f"{prefix}.event: unknown event '{entry.event}' of producer "
                f"'{entry.producer}' "
                f"(available: {', '.join(producer.cls.events)})"
            )

        actions = []
        for j, action in enumerate(entry.actions):
            location = f"{prefix}.actions[{j}]"
            location = locations.get(location, location)
            consumer = consumers.get(action.consumer)
            if consumer is None:
                valid = False
                if action.consumer not in declared["consumer"]:
                    errors.append(
                        f"{location}.consumer: unknown consumer "
                        f"'{action.consumer}' "
                        f"(available: {', '.join(consumers)})"
                    )
                continue
            try:
                params = consumer.cls.Action.model_validate(
                    action.params or {}
                )
            except ValidationError as e:
                valid = False
                # actions converted from v1 have no "params" level
                if location in locations.values():
                    errors.extend(_format_errors(location, e))
                else:
                    errors.extend(_format_errors(f"{location}.params", e))
                continue
            actions.append(RouteAction(action.consumer, params))

        if valid:
            routes.append(
                Route(
                    producer=entry.producer,
                    event=entry.event,
                    actions=tuple(actions),
                    enabled=entry.enabled,
                    description=entry.description,
                )
            )
    return routes


def _resolve_secrets(
    value: Any,
    secrets: Optional[dict[str, Any]],
    source: str,
    errors: list[str],
    location: str = "config",
) -> Any:
    """Replace all SecretRef in a configuration by the secret values."""
    if isinstance(value, SecretRef):
        if secrets is None:
            errors.append(
                f"{location}: secret '{value.name}' not found "
                f"({source} does not exist)"
            )
        elif value.name not in secrets:
            errors.append(
                f"{location}: secret '{value.name}' not found in {source}"
            )
        else:
            return secrets[value.name]
        return None
    if isinstance(value, dict):
        return {
            key: _resolve_secrets(
                item, secrets, source, errors, f"{location}.{key}"
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [
            _resolve_secrets(item, secrets, source, errors, f"{location}.{i}")
            for i, item in enumerate(value)
        ]
    return value


def validate(
    raw: Any,
    secrets: Optional[dict[str, Any]] = None,
    secrets_source: str = "secrets",
) -> GatewayConfig:
    """Validate a configuration (as loaded from YAML).

    References to secrets are resolved with 'secrets' first. A
    configuration of version 1 is converted to version 2.
    Raises ConfigError with all errors found.
    """
    errors: list[str] = []
    raw = _resolve_secrets(raw, secrets, secrets_source, errors)
    if errors:
        raise ConfigError(errors)

    version = raw.get("version", 1) if isinstance(raw, dict) else 1
    locations: dict[str, str] = {}
    if version == 1:
        raw, locations = convert_v1(raw)

    try:
        cfg = _ConfigFile.model_validate(raw)
    except ValidationError as e:
        raise ConfigError(_format_errors("config", e)) from e

    names: set[str] = set()
    resources: dict[str, list[tuple[str, str]]] = {}
    producers = _validate_plugins(
        errors, "producer", cfg.producers, registry.producers, names, resources
    )
    consumers = _validate_plugins(
        errors, "consumer", cfg.consumers, registry.consumers, names, resources
    )
    _validate_resources(errors, resources)
    declared = {
        "producer": {entry.name for entry in cfg.producers},
        "consumer": {entry.name for entry in cfg.consumers},
    }
    routes = _validate_routes(
        errors, cfg.routes, producers, consumers, declared, locations
    )

    if errors:
        raise ConfigError(errors)
    return GatewayConfig(
        producers=list(producers.values()),
        consumers=list(consumers.values()),
        routes=routes,
        version=version,
    )


def read_yaml(path: Path, loader: type = yaml.SafeLoader) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as f:
            # loader is yaml.SafeLoader or derived from it
            return yaml.load(f, Loader=loader)
    except OSError as e:
        raise ConfigError([f"{path}: {e.strerror}"]) from e
    except yaml.YAMLError as e:
        raise ConfigError([f"{path}: invalid YAML: {e}"]) from e


def load_secrets(path: Path) -> tuple[dict[str, Any], list[str]]:
    """Load a secrets file. Returns the secrets and warnings."""
    secrets = read_yaml(path) or {}
    if not isinstance(secrets, dict) or not all(
        isinstance(key, str) and not isinstance(value, (dict, list))
        for key, value in secrets.items()
    ):
        raise ConfigError([f"{path}: must contain 'name: value' entries"])

    warnings = []
    mode = path.stat().st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        warnings.append(
            f"{path}: readable by other users, restrict it with "
            f"'chmod 600 {path}'"
        )
    return secrets, warnings


def load(
    path: Union[str, Path],
    secrets_path: Union[str, Path, None] = None,
) -> GatewayConfig:
    """Load and validate a configuration file.

    Secrets are loaded from 'secrets_path', by default from 'secrets.yaml'
    in the directory of the configuration (if it exists).
    Raises ConfigError if a file cannot be read or is invalid.
    """
    path = Path(path)
    raw = read_yaml(path, ConfigLoader)

    if secrets_path is None:
        secrets_path = path.parent / SECRETS_FILE
        required = False
    else:
        secrets_path = Path(secrets_path)
        required = True

    secrets = None
    warnings: list[str] = []
    if required or secrets_path.exists():
        secrets, warnings = load_secrets(secrets_path)

    cfg = validate(raw, secrets, f"secrets file '{secrets_path}'")
    cfg.warnings.extend(warnings)
    return cfg
