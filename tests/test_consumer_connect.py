from unittest import mock

from pyee import EventEmitter

from firestation_gateway.consumers import connect
from firestation_gateway.consumers.connect import Connect

EVENTS = {
    "A_alarm": {
        "ric": "1111111",
        "keyword": "F-RWM",
        "facts": "Meldereingang",
        "source": "Pi",
        "address": {
            "street": "Teststr.",
            "housenumber": "1",
            "zipcode": "11111",
            "city": "Teststadt",
        },
    },
    "B_alarm": {
        "ric": "2222222",
        "keyword": "F-BMA",
        "facts": "BMA",
        "source": "Pi",
    },
}


def _create_consumer():
    consumer = Connect(
        name="Connect",
        emitter=EventEmitter(),
        events_config=EVENTS,
        config={"testmode": False, "token": "ABC"},
    )
    consumer.connectapi = mock.Mock()
    return consumer


def test_address_does_not_leak_into_template():
    template_address = dict(connect.operation["Address"])
    consumer = _create_consumer()

    consumer.handle_event("A_alarm", {})

    assert connect.operation["Address"] == template_address


def test_address_does_not_leak_into_next_event():
    consumer = _create_consumer()

    consumer.handle_event("A_alarm", {})
    consumer.handle_event("B_alarm", {})

    op_a = consumer.connectapi.send_operation.call_args_list[0].args[0]
    op_b = consumer.connectapi.send_operation.call_args_list[1].args[0]
    assert op_a["Address"]["City"] == "Teststadt"
    assert op_b["Address"]["City"] != "Teststadt"
