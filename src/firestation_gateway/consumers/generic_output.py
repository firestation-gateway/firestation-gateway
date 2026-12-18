import logging

from periphery import GPIO
from pydantic import Field

from firestation_gateway.plugin import (
    ActionParams,
    Consumer,
    Event,
    PluginParams,
    gpio_resource,
)

LOGGER = logging.getLogger(__name__)


class GenericPrintout(Consumer):
    type = "generic-printout"

    def setup(self) -> None:
        LOGGER.info("%s: activated", self.name)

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

    @classmethod
    def resources(cls, params: PluginParams) -> tuple[str, ...]:
        assert isinstance(params, cls.Params)
        return gpio_resource(params.path, params.line)

    def setup(self) -> None:
        self.params: GenericOutput.Params
        self.pin_out = GPIO(self.params.path, self.params.line, "out")
        self.pin_out.write(self.params.default_value)
        LOGGER.info(
            "%s: Output %s line %s (default value %s)",
            self.name,
            self.params.path,
            self.params.line,
            self.params.default_value,
        )

    def close(self) -> None:
        # a GPIO line can be opened only once, e.g. again after a reload
        if self.pin_out is not None:
            self.pin_out.close()
            self.pin_out = None

    def handle(self, event: Event, action: "GenericOutput.Action") -> None:
        LOGGER.info("%s: %s -> value %s", self.name, event, action.value)
        self.pin_out.write(action.value)
