import time

from pyee import EventEmitter

from firestation_gateway.plugin import ActionParams, Consumer, Event


class RecordingConsumer(Consumer):
    def __init__(self, emitter, events_config):
        super().__init__("Recorder", emitter, events_config, {})
        self.handled = []

    def handle(self, event: Event, action: ActionParams):
        if event.event == "fail":
            raise ValueError("handler error")
        self.handled.append(event.name)


def _wait_for(condition, timeout=2.0):
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)


def test_consumer_survives_exception_in_handler():
    emitter = EventEmitter()
    consumer = RecordingConsumer(emitter, ["X_fail", "X_ok"])
    consumer.start()

    emitter.emit("X_fail", Event("X", "fail"))
    emitter.emit("X_ok", Event("X", "ok"))
    # wait until the second event is processed (or the thread died)
    _wait_for(lambda: consumer.handled)
    still_alive = consumer.is_alive()
    handled = list(consumer.handled)

    consumer.stop()
    consumer.join(timeout=2.0)

    assert still_alive
    assert handled == ["X_ok"]
    assert not consumer.is_alive()


def test_disabled_event_is_not_handled():
    consumer = RecordingConsumer(
        EventEmitter(), {"X_off": {"enabled": False}, "X_on": None}
    )

    consumer.handle_event("X_off", Event("X", "off"))
    consumer.handle_event("X_on", Event("X", "on"))

    assert consumer.handled == ["X_on"]


def test_unconfigured_event_is_ignored():
    consumer = RecordingConsumer(EventEmitter(), ["X_on"])

    consumer.handle_event("Y_on", Event("Y", "on"))

    assert not consumer.handled
