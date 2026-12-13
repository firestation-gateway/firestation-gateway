import dataclasses
from unittest import mock

from pyee import EventEmitter

from firestation_gateway.consumers.tetracontrol import Tetracontrol
from firestation_gateway.tetracontrol.model import SDSCalloutModel

EVENTS = {
    "RWM_alarm": {
        "enabled": True,
        "type": "callout",
        "dest": "1234567",
        "text": "F-RWM",
    },
}


def _create_consumer():
    consumer = Tetracontrol(
        name="Tetracontrol",
        emitter=EventEmitter(),
        events_config=EVENTS,
        params={"testmode": True, "token": "XYZ", "url": "http://test"},
    )
    # leave testmode after construction to avoid the connection test,
    # but validate each SDS with the model instead of sending it
    consumer.testmode = False
    consumer.tetracontrol = mock.Mock()
    consumer.tetracontrol.sds.side_effect = lambda data: mock.Mock(
        text=str(dataclasses.asdict(SDSCalloutModel(**data)))
    )
    return consumer


def test_callout_conum_wraps_around():
    consumer = _create_consumer()

    for _ in range(600):
        consumer.handle_event("RWM_alarm", {})

    conums = [
        c.args[0]["CONum"] for c in consumer.tetracontrol.sds.call_args_list
    ]
    assert len(conums) == 600
    assert conums[0] == 1
    assert conums[249] == 250
    assert conums[250] == 1
    assert all(1 <= n <= 250 for n in conums)
