import time
from typing import Any

from pyee import EventEmitter

from firestation_gateway.consumers.base import BaseConsumerQueued


class FailingConsumer(BaseConsumerQueued):
    def __init__(self, emitter):
        super().__init__("Failing", emitter, ["evt_fail", "evt_ok"])
        self.handled = []

    def handle_event(self, event_name: str, data: Any):
        if event_name == "evt_fail":
            raise ValueError("handler error")
        self.handled.append(event_name)


def test_consumer_survives_exception_in_handler():
    emitter = EventEmitter()
    consumer = FailingConsumer(emitter)
    consumer.start()

    emitter.emit("evt_fail", {})
    emitter.emit("evt_ok", {})
    # wait until the second event is processed (or the thread died)
    deadline = time.monotonic() + 2.0
    while not consumer.handled and time.monotonic() < deadline:
        time.sleep(0.01)
    still_alive = consumer.is_alive()
    handled = list(consumer.handled)

    consumer.stop()
    consumer.join(timeout=2.0)

    assert still_alive
    assert handled == ["evt_ok"]
