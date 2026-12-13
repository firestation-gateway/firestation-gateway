from pyee import EventEmitter

from firestation_gateway.plugin import Event
from firestation_gateway.producers.generic_input import GenericInput
from firestation_gateway.producers.genius import (
    COUNTER_VALUE_ACTIVE,
    COUNTER_VALUE_ALARM,
    Genius,
)


def _record(emitter, names):
    received = []
    for name in names:
        emitter.on(name, lambda data, n=name: received.append((n, data)))
    return received


def _feed(producer, active_ticks):
    """Simulate the input being active for 'active_ticks' samples."""
    for _ in range(active_ticks):
        producer._btn_counter += 1
        producer._state_machine()
    producer._btn_counter = 0
    producer._state_machine()


def test_genius_alarm_and_selftest_events():
    emitter = EventEmitter()
    received = _record(emitter, ["RWM_alarm", "RWM_selftest", "RWM_idle"])
    genius = Genius("RWM", emitter, {}, {"line": -1})

    # short press -> selftest
    _feed(genius, int(COUNTER_VALUE_ACTIVE) + 2)
    # long press -> alarm
    _feed(genius, int(COUNTER_VALUE_ALARM) + 2)

    assert [n for n, _ in received] == [
        "RWM_selftest",
        "RWM_idle",
        "RWM_alarm",
        "RWM_idle",
    ]
    for name, data in received:
        assert isinstance(data, Event)
        assert data.producer == "RWM"
        assert data.name == name


def test_generic_input_alarm_event():
    emitter = EventEmitter()
    received = _record(emitter, ["Input1_alarm", "Input1_idle"])
    config = {"line": -1, "time_debounce": 500, "time_alarm": 1000}
    generic_input = GenericInput("Input1", emitter, {}, config)

    _feed(generic_input, int(generic_input.cnt_alarm) + 2)

    assert [n for n, _ in received] == ["Input1_alarm", "Input1_idle"]
    assert received[0][1].event == "alarm"


def test_producer_declares_events():
    assert Genius.type == "genius"
    assert set(Genius.events) == {"alarm", "selftest", "idle"}
    assert GenericInput.type == "generic-input"
    assert set(GenericInput.events) == {"alarm", "idle"}
