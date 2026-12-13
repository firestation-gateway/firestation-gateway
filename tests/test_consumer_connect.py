import copy
from unittest import mock

import pytest
import yaml
from pydantic import ValidationError

from firestation_gateway.consumers import connect
from firestation_gateway.consumers.connect import Connect
from firestation_gateway.plugin import Event

ACTIONS = {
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


def _action(name):
    return Connect.Action.model_validate(ACTIONS[name])


def _create_consumer():
    consumer = Connect(
        name="Connect",
        params={"testmode": False, "token": "ABC"},
    )
    consumer.connectapi = mock.Mock()
    return consumer


def test_address_does_not_leak_into_template():
    template = copy.deepcopy(connect.operation)
    consumer = _create_consumer()

    consumer.handle_event(Event("A", "alarm"), _action("A_alarm"))

    assert connect.operation == template


def test_address_does_not_leak_into_next_event():
    consumer = _create_consumer()

    consumer.handle_event(Event("A", "alarm"), _action("A_alarm"))
    consumer.handle_event(Event("B", "alarm"), _action("B_alarm"))

    op_a = consumer.connectapi.send_operation.call_args_list[0].args[0]
    op_b = consumer.connectapi.send_operation.call_args_list[1].args[0]
    assert op_a["Address"]["City"] == "Teststadt"
    assert "Address" not in op_b


@pytest.mark.parametrize(
    "address", [None, {}, {"street": "", "city": ""}], ids=str
)
def test_no_address_is_sent_if_not_configured(address):
    consumer = _create_consumer()
    action = Connect.Action.model_validate(
        {**ACTIONS["B_alarm"], "address": address}
    )

    consumer.handle_event(Event("B", "alarm"), action)

    op = consumer.connectapi.send_operation.call_args.args[0]
    assert "Address" not in op
    assert op["Keyword"] == "F-BMA"


def test_configured_url_is_used():
    consumer = Connect(
        name="Connect",
        params={"token": "ABC", "url": "https://example.org/"},
    )
    with mock.patch("requests.post") as post:
        post.return_value.status_code = 204
        consumer.handle_event(Event("A", "alarm"), _action("A_alarm"))

    assert post.call_args.args[0] == (
        "https://example.org/interfaces/public/operation"
    )
    assert post.call_args.kwargs["headers"]["Authorization"] == "bearer ABC"


def _errors(**params):
    with pytest.raises(ValidationError) as e:
        Connect.Action.model_validate(params)
    return {".".join(map(str, err["loc"])) for err in e.value.errors()}


@pytest.mark.parametrize("keyword", [{}, {"keyword": ""}, {"keyword": " "}])
def test_keyword_is_required(keyword):
    # the Connect API rejects an operation without keyword (HTTP 400)
    assert _errors(ric="1111111", **keyword) == {"keyword"}


@pytest.mark.parametrize("city", [{}, {"city": ""}, {"city": " "}])
def test_city_is_required_with_an_address(city):
    # the Connect API rejects an address without city (HTTP 400)
    address = {"street": "Teststr.", **city}
    assert _errors(keyword="F-RWM", address=address) == {"address.city"}


@pytest.mark.parametrize("ric", ["1231234", "0012345", "1231234_23", "12a"])
def test_ric_is_sent_unchanged(ric):
    # free text in the Connect API, e.g. with a sub-address: 1231234_23
    consumer = _create_consumer()
    action = Connect.Action.model_validate({**ACTIONS["B_alarm"], "ric": ric})

    consumer.handle_event(Event("B", "alarm"), action)

    op = consumer.connectapi.send_operation.call_args.args[0]
    assert op["Ric"] == ric


def test_ric_without_quotes_is_rejected():
    # YAML reads 1231234_23 as number 123123423
    ric = yaml.safe_load("ric: 1231234_23")["ric"]
    assert _errors(ric=ric, keyword="F-RWM") == {"ric"}


def test_address_with_city_only():
    action = Connect.Action.model_validate(
        {"keyword": "F-RWM", "address": {"city": "Teststadt"}}
    )
    assert action.address.city == "Teststadt"
