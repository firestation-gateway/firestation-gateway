"""Registry of all available producer and consumer types.

Built-in plugins are always available. Other packages can provide
additional plugins via entry points, e.g. in their pyproject.toml:

    [project.entry-points."firestation_gateway.producers"]
    my-input = "my_package.my_module:MyInput"

    [project.entry-points."firestation_gateway.consumers"]
    my-output = "my_package.my_module:MyOutput"

The entry point name is the type name used in the configuration.
"""

import logging
from importlib.metadata import entry_points
from typing import Any, Optional

from .consumers import Connect, GenericOutput, GenericPrintout, Tetracontrol
from .plugin import Consumer, Plugin, Producer
from .producers import GenericInput, Genius, Schedule

LOGGER = logging.getLogger(__name__)

PRODUCER_GROUP = "firestation_gateway.producers"
CONSUMER_GROUP = "firestation_gateway.consumers"


class Registry:
    """Registry of plugin classes of one kind (producers or consumers)."""

    def __init__(
        self,
        group: str,
        base: type[Plugin],
        builtins: list[type[Plugin]],
    ) -> None:
        self.group = group
        self.base = base
        self._builtins = builtins
        self._plugins: Optional[dict[str, type[Plugin]]] = None

    def _load(self) -> dict[str, type[Plugin]]:
        plugins = {cls.type: cls for cls in self._builtins}
        for ep in entry_points(group=self.group):
            if ep.name in plugins:
                LOGGER.warning(
                    "Plugin '%s' (%s): type already registered, ignored.",
                    ep.name,
                    ep.value,
                )
                continue
            try:
                cls = ep.load()
            except Exception:  # pylint: disable=broad-exception-caught
                # a broken plugin must not prevent the gateway from starting
                LOGGER.exception(
                    "Plugin '%s' (%s): load failed.", ep.name, ep.value
                )
                continue
            if not (isinstance(cls, type) and issubclass(cls, self.base)):
                LOGGER.error(
                    "Plugin '%s' (%s): not a subclass of %s, ignored.",
                    ep.name,
                    ep.value,
                    self.base.__name__,
                )
                continue
            LOGGER.info("Plugin '%s' loaded (%s).", ep.name, ep.value)
            plugins[ep.name] = cls
        return plugins

    @property
    def plugins(self) -> dict[str, type[Plugin]]:
        """All registered plugins by type name (loaded on first access)."""
        if self._plugins is None:
            self._plugins = self._load()
        return self._plugins

    def get(self, type_name: str) -> Optional[type[Plugin]]:
        """Return the plugin class for a type name or None."""
        return self.plugins.get(type_name)

    def types(self) -> list[str]:
        """Return all registered type names."""
        return sorted(self.plugins)


producers = Registry(
    PRODUCER_GROUP, Producer, [Genius, GenericInput, Schedule]
)
consumers = Registry(
    CONSUMER_GROUP,
    Consumer,
    [Tetracontrol, Connect, GenericPrintout, GenericOutput],
)


def schema() -> dict[str, Any]:
    """Describe all plugin types, e.g. to generate forms in a front-end.

    Returns the declared events of each producer and the JSON schema of
    the parameters ("params") and consumer actions ("action").
    """
    return {
        "producers": {
            name: {
                "events": list(cls.events),
                "params": cls.Params.model_json_schema(),
            }
            for name, cls in sorted(producers.plugins.items())
            if issubclass(cls, Producer)
        },
        "consumers": {
            name: {
                "params": cls.Params.model_json_schema(),
                "action": cls.Action.model_json_schema(),
            }
            for name, cls in sorted(consumers.plugins.items())
            if issubclass(cls, Consumer)
        },
    }
