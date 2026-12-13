import pytest

from firestation_gateway.plugin import ActionParams, Consumer, Event
from firestation_gateway.router import Route, RouteAction, Router


class QueueConsumer(Consumer):
    def submitted(self):
        items = []
        while not self.event_queue.empty():
            items.append(self.event_queue.get_nowait())
        return items


def _action(consumer, **params):
    return RouteAction(consumer, ActionParams(**params))


def test_event_is_routed_to_all_actions():
    a, b = QueueConsumer("A"), QueueConsumer("B")
    router = Router(
        [Route("RWM", "alarm", (_action("A"), _action("B"), _action("A")))],
        {"A": a, "B": b},
    )

    router.publish(Event("RWM", "alarm"))

    assert len(a.submitted()) == 2
    assert len(b.submitted()) == 1


def test_only_matching_routes():
    a = QueueConsumer("A")
    router = Router(
        [
            Route("RWM", "alarm", (_action("A"),)),
            Route("RWM", "idle", (_action("A"),)),
            Route("BMA", "alarm", (_action("A"),)),
        ],
        {"A": a},
    )

    router.publish(Event("RWM", "idle"))

    [(event, _)] = a.submitted()
    assert event.name == "RWM_idle"


def test_disabled_route_is_skipped():
    a = QueueConsumer("A")
    router = Router(
        [Route("RWM", "alarm", (_action("A"),), enabled=False)], {"A": a}
    )

    router.publish(Event("RWM", "alarm"))

    assert not a.submitted()


def test_unknown_consumer():
    with pytest.raises(ValueError, match="Unknown consumer 'X'"):
        Router([Route("RWM", "alarm", (_action("X"),))], {})


def test_disabled_route_log_contains_description(caplog):
    a = QueueConsumer("A")
    router = Router(
        [
            Route(
                "RWM",
                "alarm",
                (_action("A"),),
                enabled=False,
                description="SDS off",
            )
        ],
        {"A": a},
    )

    with caplog.at_level("INFO"):
        router.publish(Event("RWM", "alarm"))

    assert "Route 'SDS off' for 'RWM_alarm' disabled" in caplog.text
