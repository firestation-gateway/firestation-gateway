"""Base classes and data types for producer and consumer plugins.

A producer detects something (e.g. an input) and emits events. A consumer
reacts to events (e.g. sends an SDS). Each plugin runs in its own thread.
Plugins are registered by a type name, see ``registry.py``.

Each plugin describes its parameters with pydantic models:
  - ``Params``: parameters of a plugin instance ("params" in the config).
  - ``Action`` (consumers only): parameters per event ("events" in the
    config), e.g. destination and text of an SDS.
"""

import builtins
import dataclasses
import datetime
import logging
import queue
import threading
from typing import Annotated, Any, ClassVar, Optional, Union

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

LOGGER = logging.getLogger(__name__)


def _reject_number(value: Any) -> Any:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        raise ValueError(
            "must be text, put the value in quotes "
            "(YAML reads 0123 as number 83 and 0000 as 0)"
        )
    return value


# Text that often looks like a number, e.g. a zip code. Numbers are
# rejected, because YAML silently changes values with leading zeros.
NumberText = Annotated[str, BeforeValidator(_reject_number)]
# Identifier consisting of digits only, e.g. ISSI or RIC.
# (pattern before validator, otherwise the pattern is missing in the
# JSON schema)
DigitString = Annotated[
    str, Field(pattern=r"^\d+$"), BeforeValidator(_reject_number)
]


class PluginParams(BaseModel):
    """Base class for the parameters of a plugin instance."""

    # unknown keys are errors, so typos in the config do not go unnoticed
    model_config = ConfigDict(extra="forbid", coerce_numbers_to_str=True)


class ActionParams(BaseModel):
    """Base class for the per-event parameters of a consumer."""

    model_config = ConfigDict(extra="forbid", coerce_numbers_to_str=True)

    enabled: bool = Field(default=True, description="Event is enabled")


@dataclasses.dataclass(frozen=True)
class Event:
    """Event emitted by a producer."""

    # name of the producer instance, e.g. "RWM"
    producer: str
    # event type of the producer, e.g. "alarm"
    event: str
    timestamp: datetime.datetime = dataclasses.field(
        default_factory=datetime.datetime.now
    )
    data: dict[str, Any] = dataclasses.field(default_factory=dict)

    @property
    def name(self) -> str:
        """Event name used for routing, e.g. "RWM_alarm"."""
        return f"{self.producer}_{self.event}"


class Plugin(threading.Thread):
    """Common base of producers and consumers."""

    # type name used in the configuration, e.g. "generic-input"
    type: ClassVar[str] = ""
    # parameter schema, override with a subclass of PluginParams
    # (builtins.type: 'type' is shadowed by the class attribute above)
    Params: ClassVar[builtins.type[PluginParams]] = PluginParams

    def __init__(
        self,
        name: str,
        emitter: Any,
        events_config: Any,
        params: Union[PluginParams, dict[str, Any], None],
    ) -> None:
        super().__init__(name=name)
        self.emitter = emitter
        self.events_config = events_config
        if not isinstance(params, self.Params):
            params = self.Params.model_validate(params or {})
        self.params = params
        self.running = True

    def stop(self) -> None:
        """Stop running thread."""
        self.running = False


class Producer(Plugin):
    """Base class for producers."""

    # event types this producer emits, e.g. ("alarm", "idle")
    events: ClassVar[tuple[str, ...]] = ()

    def emit(self, event: str, **data: Any) -> Event:
        """Emit an event of this producer."""
        if event not in self.events:
            LOGGER.warning(
                "%s: Event '%s' not declared by type '%s'",
                self.name,
                event,
                self.type,
            )
        evt = Event(producer=self.name, event=event, data=data)
        self.emitter.emit(evt.name, evt)
        return evt


class Consumer(Plugin):
    """Base class for consumers.

    All configured events are put into a queue and handled one after the
    other in the consumer thread. Subclasses implement ``handle()``.
    """

    # per-event parameter schema, override with a subclass of ActionParams
    Action: ClassVar[type[ActionParams]] = ActionParams

    def __init__(
        self,
        name: str,
        emitter: Any,
        events_config: Any,
        params: Union[PluginParams, dict[str, Any], None],
    ) -> None:
        if not isinstance(events_config, dict):
            # only event names given, use default parameters
            events_config = dict.fromkeys(events_config or ())
        actions = {
            event_name: (
                action
                if isinstance(action, self.Action)
                else self.Action.model_validate(action or {})
            )
            for event_name, action in events_config.items()
        }
        super().__init__(name, emitter, actions, params)
        self.events_config: dict[str, ActionParams]
        self.event_queue: queue.Queue = queue.Queue()
        for event_name in self.events_config:
            # Add all configured events
            # Note: each handler runs in the context of the emitter.
            emitter.on(event_name, self._create_handler(event_name))

    # this function runs in the context of the emitter
    def _create_handler(self, event_name):
        def handler(data):
            self.event_queue.put((event_name, data))

        return handler

    def run(self) -> None:
        """Main loop handling all events from queue."""
        while self.running:
            event_name, data = self.event_queue.get()
            if event_name is None:
                # stop request, see stop()
                continue
            try:
                self.handle_event(event_name, data)
            except Exception:  # pylint: disable=broad-exception-caught
                # never let a single event terminate the consumer thread,
                # otherwise all following events would be lost
                LOGGER.exception(
                    "%s: Error while handling event '%s'",
                    self.name,
                    event_name,
                )

    def stop(self) -> None:
        """Stop running thread."""
        super().stop()
        # send fake event to queue for release q.get()
        self.event_queue.put((None, None))

    def handle_event(self, event_name: str, data: Any) -> None:
        """Look up the action of an event and pass it to handle()."""
        LOGGER.debug("%s: Event='%s', data='%s'", self.name, event_name, data)
        action: Optional[ActionParams] = self.events_config.get(event_name)
        if action is None:
            return
        if not action.enabled:
            LOGGER.info("%s: Event '%s' disabled", self.name, event_name)
            return
        self.handle(data, action)

    def handle(self, event: Event, action: ActionParams) -> None:
        """Handle a single event. Override in subclasses."""
