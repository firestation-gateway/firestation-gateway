import logging
from typing import Any

from periphery import GPIO
from pydantic import Field

from firestation_gateway.plugin import (
    ActionParams,
    Consumer,
    Event,
    PluginParams,
)

LOGGER = logging.getLogger(__name__)


class GenericPrintout(Consumer):
    type = "generic-printout"

    def __init__(
        self,
        name: str,
        emitter: Any,
        events_config: Any,
        params: Any,
    ) -> None:
        super().__init__(name, emitter, events_config, params)
        LOGGER.info("%s: activated", name)
        LOGGER.debug(self.events_config)

    def handle(self, event: Event, action: ActionParams) -> None:
        LOGGER.info("%s: %s", self.name, event)


class GenericOutput(Consumer):
    type = "generic-output"

    class Params(PluginParams):
        line: int = Field(ge=0, description="GPIO line number")
        path: str = Field(
            default="/dev/gpiochip0", description="GPIO chip device"
        )
        default_value: bool = Field(
            default=False, description="Output value at start"
        )

    class Action(ActionParams):
        value: bool = Field(
            default=False, description="Output value on this event"
        )

    def __init__(
        self,
        name: str,
        emitter: Any,
        events_config: Any,
        params: Any,
    ) -> None:
        super().__init__(name, emitter, events_config, params)
        self.params: GenericOutput.Params
        self.pin_out = GPIO(self.params.path, self.params.line, "out")
        self.pin_out.write(self.params.default_value)
        LOGGER.info(
            "%s: Output %s line %s (default value %s)",
            name,
            self.params.path,
            self.params.line,
            self.params.default_value,
        )

    def handle(self, event: Event, action: "GenericOutput.Action") -> None:
        LOGGER.info("%s: %s -> value %s", self.name, event, action.value)
        self.pin_out.write(action.value)
