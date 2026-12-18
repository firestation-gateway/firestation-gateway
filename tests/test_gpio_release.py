"""GPIO lines are released when the plugins stop (e.g. on a reload).

The kernel opens a GPIO line only once: a reload with GPIO plugins fails
with "Device or resource busy" if the old plugins keep their lines.
"""

import errno

import pytest
from periphery import GPIOError

from firestation_gateway import config
from firestation_gateway.consumers.generic_output import GenericOutput
from firestation_gateway.gateway import Gateway, Runner
from firestation_gateway.producers.generic_input import GenericInput
from firestation_gateway.producers.genius import Genius


class FakeGPIO:
    """GPIO line that can be opened only once, like with the kernel."""

    opened: set = set()

    def __init__(self, path, line, direction, **kwargs):
        if (path, line) in FakeGPIO.opened:
            raise GPIOError(
                errno.EBUSY, "Opening input line handle: Device or resource busy"
            )
        FakeGPIO.opened.add((path, line))
        self.key = (path, line)

    def read(self):
        return False

    def write(self, value):
        pass

    def close(self):
        FakeGPIO.opened.discard(self.key)


@pytest.fixture(autouse=True)
def fake_gpio(monkeypatch):
    FakeGPIO.opened = set()
    for module in ("generic_input", "genius"):
        monkeypatch.setattr(
            f"firestation_gateway.producers.{module}.GPIO", FakeGPIO
        )
    monkeypatch.setattr(
        "firestation_gateway.consumers.generic_output.GPIO", FakeGPIO
    )
    monkeypatch.setattr("firestation_gateway.gateway.LOOP_INTERVAL", 0.05)


def _cfg():
    def spec(cls, name, **params):
        return config.PluginSpec(cls, name, cls.Params(**params))

    return config.GatewayConfig(
        producers=[
            spec(GenericInput, "RWM", line=27, time_alarm=0),
            spec(Genius, "Genius", line=22),
        ],
        consumers=[spec(GenericOutput, "Out", line=5)],
        routes=[],
    )


def test_stop_releases_gpio_lines():
    gateway = Gateway(_cfg())
    gateway.start()
    gateway.stop(timeout=2.0)

    assert not FakeGPIO.opened


def test_failed_create_releases_gpio_lines():
    cfg = _cfg()
    # the second producer cannot open its line
    FakeGPIO.opened.add(("/dev/gpiochip0", 22))

    with pytest.raises(GPIOError):
        Gateway(cfg)

    assert FakeGPIO.opened == {("/dev/gpiochip0", 22)}


def test_reload_with_gpio_lines():
    runner = Runner(_cfg(), _cfg, config_path=None)
    runner.gateway = runner._start(runner.cfg)
    try:
        runner._do_reload()

        assert runner.status.snapshot()["reload"]["ok"] is True
    finally:
        runner.gateway.stop(timeout=2.0)
