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
import os
import queue
import threading
import time
from typing import (
    Annotated,
    Any,
    Callable,
    ClassVar,
    Optional,
    TypeVar,
    Union,
)

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

LOGGER = logging.getLogger(__name__)

# a producer calling heartbeat() is unhealthy without heartbeat for this
# time in s
HEARTBEAT_TIMEOUT = 10.0
# a consumer is unhealthy when handling a single event takes longer than
# this time in s (including retries)
BUSY_TIMEOUT = 300.0
# max. delay between two retries in s
RETRY_DELAY_MAX = 60.0

T = TypeVar("T")


def _reject_number(value: Any) -> Any:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        raise ValueError(
            "must be text, put the value in quotes "
            "(YAML reads 0123 as number 83 and 0000 as 0)"
        )
    return value


# JSON schema marker of texts which must be quoted in the YAML file (the
# documentation says so, the web form removes quotes typed by mistake)
QUOTED = {"x-quoted": True}
DIGITS_PATTERN = r"^\d+$"
TIME_OF_DAY_PATTERN = r"^([01]\d|2[0-3]):[0-5]\d$"

# Text that often looks like a number, e.g. a zip code or RIC. Numbers are
# rejected, because YAML silently changes values with leading zeros.
NumberText = Annotated[
    str, Field(json_schema_extra=QUOTED), BeforeValidator(_reject_number)
]
# Identifier consisting of digits only, e.g. ISSI or GSSI.
# (pattern before validator, otherwise the pattern is missing in the
# JSON schema)
DigitString = Annotated[
    str,
    Field(pattern=DIGITS_PATTERN, json_schema_extra=QUOTED),
    BeforeValidator(_reject_number),
]
# Time of day as text "HH:MM". Unquoted, YAML reads 10:05 as the base 60
# number 605.
TimeOfDay = Annotated[str, Field(pattern=TIME_OF_DAY_PATTERN)]


class PluginParams(BaseModel):
    """Base class for the parameters of a plugin instance."""

    # unknown keys are errors, so typos in the config do not go unnoticed
    model_config = ConfigDict(extra="forbid", coerce_numbers_to_str=True)


class RetryParams(PluginParams):
    """Parameters for consumers retrying after temporary errors.

    The limits keep the total time of all retries below BUSY_TIMEOUT.
    """

    retries: int = Field(
        default=3,
        ge=0,
        le=5,
        description="Number of retries after a temporary error "
        "(e.g. network error)",
    )
    retry_delay: float = Field(
        default=2.0,
        ge=0,
        le=10,
        description="Delay before the first retry in s, doubled for each "
        "further retry",
    )


class RetryableError(Exception):
    """Temporary error, the operation can be retried (see Consumer.retry)."""


class DeliveryError(Exception):
    """An action of a consumer failed (e.g. SDS not sent).

    Raised by Consumer.handle(): the message is logged as error (without
    traceback) and reported as failed delivery.
    """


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


def gpio_resource(path: str, line: int) -> tuple[str, ...]:
    """Resource of a GPIO line for Plugin.resources() (none if simulated).

    The path is normalized ("/dev//gpiochip0" is "/dev/gpiochip0"),
    without accessing the file system.
    """
    if line < 0:
        return ()
    return (f"GPIO line {line} of {os.path.normpath(path)}",)


class Plugin(threading.Thread):
    """Common base of producers and consumers.

    Subclasses do not override __init__(), but setup() to initialize
    themselves with the validated parameters in self.params.
    """

    # type name used in the configuration, e.g. "generic-input"
    type: ClassVar[str] = ""
    # parameter schema, override with a subclass of PluginParams
    # (builtins.type: 'type' is shadowed by the class attribute above)
    # astroid cannot infer builtins.type[...] (valid since Python 3.9)
    # pylint: disable-next=unsubscriptable-object
    Params: ClassVar[builtins.type[PluginParams]] = PluginParams

    def __init__(
        self,
        name: str,
        params: Union[PluginParams, dict[str, Any], None] = None,
    ) -> None:
        # daemon: a hanging plugin must not prevent the process from exiting
        super().__init__(name=name, daemon=True)
        if not isinstance(params, self.Params):
            params = self.Params.model_validate(params or {})
        self.params = params
        self.running = True

    @classmethod
    def resources(cls, params: PluginParams) -> tuple[str, ...]:
        """Resources only one plugin can use, e.g. a GPIO line.

        The configuration is invalid if two plugins name the same
        resource: the second one could not open it and the gateway would
        not start. Override in subclasses, e.g. with gpio_resource(). The
        texts appear in error messages.
        """
        del params
        return ()

    def setup(self) -> None:
        """Initialize the plugin. Override in subclasses."""

    def stop(self) -> None:
        """Stop running thread."""
        self.running = False

    def close(self) -> None:
        """Release resources opened in setup() (e.g. a GPIO line).

        Called after the thread has stopped, or instead of starting it if
        the creation of another plugin failed. Override in subclasses.
        """

    def health(self) -> Optional[str]:
        """Return a description of the problem or None if healthy."""
        if not self.is_alive():
            return "thread is not running"
        return None


class Producer(Plugin):
    """Base class for producers.

    Events are passed to the 'publish' callback (usually the router).
    """

    # event types this producer emits, e.g. ("alarm", "idle")
    events: ClassVar[tuple[str, ...]] = ()

    def __init__(
        self,
        name: str,
        params: Union[PluginParams, dict[str, Any], None] = None,
        publish: Optional[Callable[[Event], None]] = None,
    ) -> None:
        super().__init__(name, params)
        self.publish = publish or (lambda event: None)
        self._last_heartbeat: Optional[float] = None
        self.setup()

    def heartbeat(self) -> None:
        """Signal that the producer is working.

        Producers with a loop should call this in each iteration, so a
        hanging producer (e.g. blocked by a GPIO access) is detected.
        """
        self._last_heartbeat = time.monotonic()

    def health(self) -> Optional[str]:
        problem = super().health()
        if problem is None and self._last_heartbeat is not None:
            age = time.monotonic() - self._last_heartbeat
            if age > HEARTBEAT_TIMEOUT:
                problem = f"no heartbeat for {age:.0f}s"
        return problem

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
        self.publish(evt)
        return evt


class Consumer(Plugin):
    """Base class for consumers.

    Events are submitted together with the action to execute, put into a
    queue and handled one after the other in the consumer thread.
    Subclasses implement ``handle()``.
    """

    # per-event parameter schema, override with a subclass of ActionParams
    # astroid cannot infer builtins.type[...] (valid since Python 3.9)
    # pylint: disable-next=unsubscriptable-object
    Action: ClassVar[builtins.type[ActionParams]] = ActionParams

    def __init__(
        self,
        name: str,
        params: Union[PluginParams, dict[str, Any], None] = None,
        report: Optional[Callable[[str, Event, bool, str], None]] = None,
    ) -> None:
        super().__init__(name, params)
        self.event_queue: queue.Queue = queue.Queue()
        self._busy_since: Optional[float] = None
        # callback for the result of each action (e.g. the status)
        self.report = report or (lambda name, event, ok, message: None)
        self.setup()

    def health(self) -> Optional[str]:
        problem = super().health()
        busy_since = self._busy_since
        if problem is None and busy_since is not None:
            age = time.monotonic() - busy_since
            if age > BUSY_TIMEOUT:
                problem = f"handling an event for {age:.0f}s"
        return problem

    def submit(
        self,
        event: Event,
        action: Union[ActionParams, dict[str, Any], None] = None,
    ) -> None:
        """Queue an event with its action. Thread safe."""
        if not isinstance(action, self.Action):
            action = self.Action.model_validate(action or {})
        self.event_queue.put((event, action))

    def run(self) -> None:
        """Main loop handling all events from queue."""
        while True:
            event, action = self.event_queue.get()
            if event is None:
                # stop request, see stop(): all events queued before are
                # handled already
                break
            self._busy_since = time.monotonic()
            try:
                self.handle_event(event, action)
            except Exception as e:  # pylint: disable=broad-exception-caught
                # never let a single event terminate the consumer thread,
                # otherwise all following events would be lost
                LOGGER.exception(
                    "%s: Error while handling event '%s'",
                    self.name,
                    event.name,
                )
                self.report(self.name, event, False, f"Error: {e}")
            finally:
                self._busy_since = None

    def stop(self) -> None:
        """Stop the thread after all queued events are handled."""
        super().stop()
        # stop marker at the end of the queue, see run()
        self.event_queue.put((None, None))

    def handle_event(self, event: Event, action: ActionParams) -> None:
        """Check whether the action is enabled and pass it to handle().

        Reports the result of the action (see DeliveryError).
        """
        LOGGER.debug("%s: %s, %s", self.name, event, action)
        if not action.enabled:
            LOGGER.info("%s: Action for '%s' disabled", self.name, event.name)
            return
        try:
            self.handle(event, action)
        except DeliveryError as e:
            LOGGER.error("%s: %s", self.name, e)
            self.report(self.name, event, False, str(e))
            return
        testmode = getattr(self.params, "testmode", False)
        self.report(self.name, event, True, "testmode" if testmode else "")

    def handle(self, event: Event, action: ActionParams) -> None:
        """Handle a single event. Override in subclasses."""

    def retry(self, func: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        """Call func(*args, **kwargs), retry it if it raises RetryableError.

        The number of retries and the delay are taken from the parameters
        (see RetryParams). Raises the last RetryableError if all retries
        failed.
        """
        retries = getattr(self.params, "retries", 0)
        delay = getattr(self.params, "retry_delay", 0.0)
        for attempt in range(retries + 1):
            try:
                return func(*args, **kwargs)
            except RetryableError as e:
                if attempt >= retries:
                    raise
                wait = min(delay * 2**attempt, RETRY_DELAY_MAX)
                LOGGER.warning(
                    "%s: %s - retry %d/%d in %.0fs",
                    self.name,
                    e,
                    attempt + 1,
                    retries,
                    wait,
                )
                time.sleep(wait)
        raise AssertionError("not reached")
