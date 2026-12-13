import time

from firestation_gateway.plugin import ActionParams, Consumer, Event


class RecordingConsumer(Consumer):
    def setup(self):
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
    consumer = RecordingConsumer("Recorder")
    consumer.start()

    consumer.submit(Event("X", "fail"))
    consumer.submit(Event("X", "ok"))
    # wait until the second event is processed (or the thread died)
    _wait_for(lambda: consumer.handled)
    still_alive = consumer.is_alive()
    handled = list(consumer.handled)

    consumer.stop()
    consumer.join(timeout=2.0)

    assert still_alive
    assert handled == ["X_ok"]
    assert not consumer.is_alive()


def test_disabled_action_is_not_handled():
    consumer = RecordingConsumer("Recorder")

    consumer.handle_event(Event("X", "off"), ActionParams(enabled=False))
    consumer.handle_event(Event("X", "on"), ActionParams())

    assert consumer.handled == ["X_on"]


def test_submit_validates_action():
    consumer = RecordingConsumer("Recorder")

    consumer.submit(Event("X", "on"), {"enabled": False})

    _, action = consumer.event_queue.get_nowait()
    assert isinstance(action, ActionParams)
    assert action.enabled is False
