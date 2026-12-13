"""Base classes and data types for producer and consumer plugins.

A producer detects something (e.g. an input) and emits events. A consumer
reacts to events (e.g. sends an SDS). Each plugin runs in its own thread.
Plugins are registered by a type name, see ``registry.py``.
"""

import dataclasses
import datetime
import logging
import queue
import threading
from typing import Any, ClassVar

LOGGER = logging.getLogger(__name__)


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

    def __init__(
        self,
        name: str,
        emitter: Any,
        events_config: Any,
        config: dict[str, Any],
    ) -> None:
        super().__init__(name=name)
        self.emitter = emitter
        self.events_config = events_config
        self.config = config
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
    other in the consumer thread by ``handle_event()``.
    """

    def __init__(
        self,
        name: str,
        emitter: Any,
        events_config: Any,
        config: dict[str, Any],
    ) -> None:
        super().__init__(name, emitter, events_config, config)
        self.event_queue: queue.Queue = queue.Queue()
        for event_name in events_config:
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
        self.event_queue.put(("system_stop", None))

    def handle_event(self, event_name: str, data: Any) -> None:
        """Handle a single event. Override in subclasses."""
