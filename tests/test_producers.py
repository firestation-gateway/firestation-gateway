from firestation_gateway.plugin import Event
from firestation_gateway.producers.generic_input import GenericInput
from firestation_gateway.producers.genius import (
    COUNTER_VALUE_ACTIVE,
    COUNTER_VALUE_ALARM,
    Genius,
)


def _feed(producer, active_ticks):
    """Simulate the input being active for 'active_ticks' samples."""
    for _ in range(active_ticks):
        producer._btn_counter += 1
        producer._state_machine()
    producer._btn_counter = 0
    producer._state_machine()


def test_genius_alarm_and_selftest_events():
    received = []
    genius = Genius("RWM", {"line": -1}, publish=received.append)

    # short press -> selftest
    _feed(genius, int(COUNTER_VALUE_ACTIVE) + 2)
    # long press -> alarm
    _feed(genius, int(COUNTER_VALUE_ALARM) + 2)

    assert [e.name for e in received] == [
        "RWM_selftest",
        "RWM_idle",
        "RWM_alarm",
        "RWM_idle",
    ]
    for event in received:
        assert isinstance(event, Event)
        assert event.producer == "RWM"


def test_generic_input_alarm_event():
    received = []
    params = {"line": -1, "time_debounce": 500, "time_alarm": 1000}
    generic_input = GenericInput("Input1", params, publish=received.append)

    _feed(generic_input, int(generic_input.cnt_alarm) + 2)

    assert [e.name for e in received] == ["Input1_alarm", "Input1_idle"]
    assert received[0].event == "alarm"


def test_producer_declares_events():
    assert Genius.type == "genius"
    assert set(Genius.events) == {"alarm", "selftest", "idle"}
    assert GenericInput.type == "generic-input"
    assert set(GenericInput.events) == {"alarm", "idle"}
