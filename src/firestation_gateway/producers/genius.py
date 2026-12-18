import time
import logging
from pathlib import Path

from periphery import GPIO
from pydantic import Field

from firestation_gateway.plugin import PluginParams, Producer, gpio_resource

LOGGER = logging.getLogger(__name__)

TIMER_PERIOD = 0.1
COUNTER_VALUE_ACTIVE = 1.0 / TIMER_PERIOD
COUNTER_VALUE_ALARM = 8.0 / TIMER_PERIOD + COUNTER_VALUE_ACTIVE


class GeniusState:
    IDLE, ACTIVE, ALARM = range(3)


class Genius(Producer):
    type = "genius"
    events = ("alarm", "selftest", "idle")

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

    @classmethod
    def resources(cls, params: PluginParams) -> tuple[str, ...]:
        assert isinstance(params, cls.Params)
        return gpio_resource(params.path, params.line)

    def setup(self) -> None:
        self.params: Genius.Params
        line = self.params.line

        if line >= 0:
            self.pin_in = GPIO(self.params.path, line, "in", inverted=True)
        else:
            self.pin_in = None
            LOGGER.warning("%s: Input is simulated (line -1)", self.name)
        self._state = GeniusState.IDLE
        self._btn_counter = 0
        self._sampling_interval = TIMER_PERIOD
        LOGGER.info("%s: Genius line %s", self.name, line)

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
        pending = GeniusState.IDLE
        if self._btn_counter > COUNTER_VALUE_ACTIVE:
            pending = GeniusState.ACTIVE
        if self._btn_counter > COUNTER_VALUE_ALARM:
            pending = GeniusState.ALARM

        # state machine

        if pending == GeniusState.IDLE and self._state == GeniusState.ACTIVE:
            # transion from ACTIV -> IDLE
            # this is a selftest
            LOGGER.debug("EVT: Selftest")

            self.emit("selftest")

        if pending == GeniusState.IDLE and self._state != GeniusState.IDLE:
            # transion from Any-State -> IDLE
            LOGGER.info("STATE: Idle")
            LOGGER.debug("EVT: Idle")
            self.emit("idle")
        elif (
            pending == GeniusState.ACTIVE and self._state != GeniusState.ACTIVE
        ):
            # transion from Any-State -> ACTIVE
            LOGGER.info("STATE: Active")
        elif pending == GeniusState.ALARM and self._state != GeniusState.ALARM:
            # transion from Any-State -> ALARM
            LOGGER.info("STATE: Alarm")
            # sending event on state alarm
            self.emit("alarm")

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
