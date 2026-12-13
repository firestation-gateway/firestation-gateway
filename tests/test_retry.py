from unittest import mock

import pytest
import requests

from firestation_gateway.consumers import Connect, Tetracontrol
from firestation_gateway.consumers.http import temporary_errors
from firestation_gateway.plugin import Event, RetryableError


def _http_error(status):
    response = requests.Response()
    response.status_code = status
    return requests.HTTPError(f"{status} Error", response=response)


def _tetracontrol(retries=3):
    consumer = Tetracontrol(
        "Tetracontrol",
        {
            "url": "http://test",
            "token": "XYZ",
            "testmode": True,
            "retries": retries,
            "retry_delay": 0,
        },
    )
    # leave testmode after construction to avoid the connection test
    consumer.testmode = False
    consumer.tetracontrol = mock.Mock()
    return consumer


CALLOUT = Tetracontrol.Action(type="callout", dest="1234567", text="F-RWM")


@pytest.mark.parametrize(
    "error",
    [
        requests.ConnectionError("no route"),
        requests.Timeout("timeout"),
        _http_error(500),
        _http_error(503),
        _http_error(429),
    ],
)
def test_temporary_errors(error):
    func = mock.Mock(side_effect=error)
    with pytest.raises(RetryableError):
        temporary_errors(func)()


@pytest.mark.parametrize("status", [400, 401, 404])
def test_permanent_http_errors(status):
    func = mock.Mock(side_effect=_http_error(status))
    with pytest.raises(requests.HTTPError):
        temporary_errors(func)()


def test_sds_is_retried_with_same_conum():
    consumer = _tetracontrol()
    consumer.tetracontrol.sds.side_effect = [
        requests.ConnectionError("no route"),
        _http_error(503),
        mock.Mock(text="OK"),
        mock.Mock(text="OK"),
    ]

    consumer.handle_event(Event("RWM", "alarm"), CALLOUT)
    consumer.handle_event(Event("RWM", "alarm"), CALLOUT)

    conums = [c.args[0]["CONum"] for c in consumer.tetracontrol.sds.mock_calls]
    # 3 tries for the first callout, 1 for the second
    assert conums == [1, 1, 1, 2]


def test_sds_gives_up_after_retries(caplog):
    consumer = _tetracontrol(retries=2)
    consumer.tetracontrol.sds.side_effect = requests.ConnectionError("down")

    consumer.handle_event(Event("RWM", "alarm"), CALLOUT)

    assert consumer.tetracontrol.sds.call_count == 3
    assert "retry 1/2" in caplog.text
    assert "retry 2/2" in caplog.text
    assert "SDS not sent (gave up)" in caplog.text


def test_sds_permanent_error_is_not_retried(caplog):
    consumer = _tetracontrol()
    consumer.tetracontrol.sds.side_effect = _http_error(401)

    consumer.handle_event(Event("RWM", "alarm"), CALLOUT)

    assert consumer.tetracontrol.sds.call_count == 1
    assert "SDS not sent: 401 Error" in caplog.text


def test_retry_delay_doubles(monkeypatch):
    sleeps = []
    monkeypatch.setattr("firestation_gateway.plugin.time.sleep", sleeps.append)
    consumer = _tetracontrol(retries=3)
    consumer.params.retry_delay = 2.0
    consumer.tetracontrol.sds.side_effect = requests.ConnectionError("down")

    consumer.handle_event(Event("RWM", "alarm"), CALLOUT)

    assert sleeps == [2.0, 4.0, 8.0]


def test_connect_is_retried():
    consumer = Connect(
        "Connect", {"token": "ABC", "retries": 1, "retry_delay": 0}
    )
    consumer.connectapi = mock.Mock()
    consumer.connectapi.send_operation.side_effect = [
        requests.Timeout("timeout"),
        None,
    ]

    consumer.handle_event(Event("RWM", "alarm"), Connect.Action(keyword="F-RWM"))

    assert consumer.connectapi.send_operation.call_count == 2


def test_retry_limits():
    with pytest.raises(ValueError):
        Tetracontrol.Params(url="x", token="x", retries=6)
    with pytest.raises(ValueError):
        Tetracontrol.Params(url="x", token="x", retry_delay=11)
