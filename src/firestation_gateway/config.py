"""Loading and validation of the configuration file.

The whole configuration is validated before any plugin is created, and
all errors are collected, so the user can fix them in one go.
"""

import dataclasses
from pathlib import Path
from typing import Any, Optional, Union

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import registry
from .plugin import Plugin, PluginParams


class ConfigError(Exception):
    """Invalid configuration, contains a list of error messages."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("\n".join(errors))
        self.errors = errors


class _PluginEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    type: str
    params: Optional[dict[str, Any]] = None
    events: Optional[dict[str, Any]] = None


class _ConfigFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    producers: list[_PluginEntry] = Field(default_factory=list)
    consumers: list[_PluginEntry] = Field(default_factory=list)


@dataclasses.dataclass
class PluginSpec:
    """Validated configuration of one plugin instance."""

    cls: type[Plugin]
    name: str
    params: PluginParams
    events_config: dict[str, Any]

    def create(self, emitter: Any) -> Plugin:
        return self.cls(
            name=self.name,
            emitter=emitter,
            events_config=self.events_config,
            params=self.params,
        )


@dataclasses.dataclass
class GatewayConfig:
    """Validated configuration of the gateway."""

    producers: list[PluginSpec]
    consumers: list[PluginSpec]


def _format_errors(prefix: str, error: ValidationError) -> list[str]:
    messages = []
    for err in error.errors():
        loc = ".".join(str(part) for part in err["loc"])
        location = f"{prefix}.{loc}" if loc else prefix
        messages.append(f"{location}: {err['msg']}")
    return messages


def _validate_params(
    errors: list[str], prefix: str, cls: type[Plugin], params: Any
) -> Optional[PluginParams]:
    try:
        return cls.Params.model_validate(params or {})
    except ValidationError as e:
        errors.extend(_format_errors(f"{prefix}.params", e))
        return None


def validate(raw: Any) -> GatewayConfig:
    """Validate a configuration (as loaded from YAML).

    Raises ConfigError with all errors found.
    """
    try:
        cfg = _ConfigFile.model_validate(raw or {})
    except ValidationError as e:
        raise ConfigError(_format_errors("config", e)) from e

    errors: list[str] = []
    names: set[str] = set()
    # all event names emitted by the configured producers
    emitted: set[str] = set()

    producers = []
    for i, entry in enumerate(cfg.producers):
        prefix = f"producers[{i}] '{entry.name}'"
        if entry.name in names:
            errors.append(f"{prefix}: name is used more than once")
        names.add(entry.name)

        cls = registry.producers.get(entry.type)
        if cls is None:
            errors.append(
                f"{prefix}.type: unknown producer type '{entry.type}' "
                f"(available: {', '.join(registry.producers.types())})"
            )
            continue
        emitted.update(f"{entry.name}_{event}" for event in cls.events)
        for event in entry.events or {}:
            if event not in cls.events:
                errors.append(
                    f"{prefix}.events.{event}: unknown event of type "
                    f"'{entry.type}' (available: {', '.join(cls.events)})"
                )

        params = _validate_params(errors, prefix, cls, entry.params)
        if params is not None:
            producers.append(
                PluginSpec(cls, entry.name, params, entry.events or {})
            )

    consumers = []
    for i, entry in enumerate(cfg.consumers):
        prefix = f"consumers[{i}] '{entry.name}'"
        if entry.name in names:
            errors.append(f"{prefix}: name is used more than once")
        names.add(entry.name)

        cls = registry.consumers.get(entry.type)
        if cls is None:
            errors.append(
                f"{prefix}.type: unknown consumer type '{entry.type}' "
                f"(available: {', '.join(registry.consumers.types())})"
            )
            continue

        actions = {}
        for event_name, action in (entry.events or {}).items():
            if event_name not in emitted:
                available = ", ".join(sorted(emitted))
                errors.append(
                    f"{prefix}.events.{event_name}: event is not emitted "
                    f"by any producer (available: {available})"
                )
            try:
                actions[event_name] = cls.Action.model_validate(action or {})
            except ValidationError as e:
                errors.extend(
                    _format_errors(f"{prefix}.events.{event_name}", e)
                )

        params = _validate_params(errors, prefix, cls, entry.params)
        if params is not None:
            consumers.append(PluginSpec(cls, entry.name, params, actions))

    if errors:
        raise ConfigError(errors)
    return GatewayConfig(producers=producers, consumers=consumers)


def load(path: Union[str, Path]) -> GatewayConfig:
    """Load and validate a configuration file.

    Raises ConfigError if the file cannot be read or is invalid.
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f)
    except OSError as e:
        raise ConfigError([f"{path}: {e.strerror}"]) from e
    except yaml.YAMLError as e:
        raise ConfigError([f"{path}: invalid YAML: {e}"]) from e
    return validate(raw)
