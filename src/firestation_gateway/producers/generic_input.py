import time
import logging
from pathlib import Path
from typing import Literal

from periphery import GPIO
from pydantic import Field

from firestation_gateway.plugin import PluginParams, Producer, gpio_resource

LOGGER = logging.getLogger(__name__)

TIMER_PERIOD = 0.1


class GenericInputState:
    IDLE, ACTIVE, ALARM = range(3)


class GenericInput(Producer):
    type = "generic-input"
    events = ("alarm", "idle")

    STATE_IDLE, STATE_ACTIVE, STATE_ALARM = range(3)

    class Params(PluginParams):
        line: int = Field(
            ge=-1,
            description="GPIO line number. -1 simulates the input: active "
            "while the file /tmp/firestation_gw_<name>_active exists.",
        )
        path: str = Field(
            default="/dev/gpiochip0", description="GPIO chip device"
        )
        bias: Literal["default", "pull_up", "pull_down", "disable"] = Field(
            default="default", description="GPIO line bias"
        )
        active_low: bool = Field(
            default=True, description="Input is active low"
        )
        time_debounce: int = Field(
            default=500, ge=0, description="Debounce time in ms"
        )
        time_alarm: int = Field(
            ge=0,
            description="Emit 'alarm' when the input is active longer than "
            "this time in ms (in addition to the debounce time)",
        )

    @classmethod
    def resources(cls, params: PluginParams) -> tuple[str, ...]:
        assert isinstance(params, cls.Params)
        return gpio_resource(params.path, params.line)

    def setup(self) -> None:
        self.params: GenericInput.Params
        line = self.params.line
        self.time_debounce = self.params.time_debounce
        self.time_alarm = self.params.time_alarm

        chip_path = "SIMULATE"
        if line >= 0:
            chip_path = self.params.path
            self.pin_in = GPIO(
                chip_path,
                line,
                "in",
                inverted=self.params.active_low,
                bias=self.params.bias,
            )
        else:
            self.pin_in = None
            LOGGER.warning("%s: Input is simulated (line -1)", self.name)

        self.cnt_active = (self.time_debounce / 1000.0) / TIMER_PERIOD
        self.cnt_alarm = (
            self.time_alarm / 1000.0
        ) / TIMER_PERIOD + self.cnt_active

        self._state = GenericInputState.IDLE
        self._btn_counter = 0
        self._sampling_interval = TIMER_PERIOD
        LOGGER.info(
            "%s: Input %s line %s, value %s",
            self.name,
            chip_path,
            line,
            self._read_input(),
        )

    def close(self) -> None:
        # a GPIO line can be opened only once, e.g. again after a reload
        if self.pin_in is not None:
            self.pin_in.close()
            self.pin_in = None

    def _read_input(self):
        if self.pin_in is not None:
            return self.pin_in.read()
        # simulate pin state
        my_file = Path("/tmp/firestation_gw_" + self.name.lower() + "_active")
        if my_file.is_file():
            return True
        return False

    def _state_machine(self):
        pending = GenericInputState.IDLE
        if self._btn_counter > self.cnt_active:
            pending = GenericInputState.ACTIVE
        if self._btn_counter > self.cnt_alarm:
            pending = GenericInputState.ALARM

        # state machine
        if (
            self._state == GenericInputState.IDLE
            and pending == GenericInputState.ACTIVE
        ):
            LOGGER.info("STATE: Idle -> Active")
        elif (
            self._state == GenericInputState.ACTIVE
            and pending == GenericInputState.ALARM
        ):
            LOGGER.info("STATE: Active -> Alarm")
            self.emit("alarm")
        if (
            pending == GenericInputState.IDLE
            and self._state != GenericInputState.IDLE
        ):
            LOGGER.info("STATE: -> Idle")
            self.emit("idle")

        if self._state != pending:
            LOGGER.debug("New state: %d -> %d", self._state, pending)

        self._state = pending

    def run(self) -> None:
        while self.running:
            t_start = time.time()
            self.heartbeat()

            if self._read_input():
                self._btn_counter += 1
            else:
                self._btn_counter = 0
            self._state_machine()

            # wait until next sampling point
            elapsed = time.time() - t_start
            sleep_time = self._sampling_interval - elapsed
            if sleep_time > 0:
                time.sleep(sleep_time)
