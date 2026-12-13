import datetime

import pytest
from pydantic import ValidationError

from firestation_gateway import config
from firestation_gateway.producers import schedule
from firestation_gateway.producers.schedule import Schedule

MONDAY = datetime.date(2026, 11, 16)


def _at(day, hhmm, second=0):
    hour, minute = (int(x) for x in hhmm.split(":"))
    return datetime.datetime.combine(day, datetime.time(hour, minute, second))


def _schedule(monkeypatch, now, **params):
    monkeypatch.setattr(Schedule, "_now", staticmethod(lambda: now))
    received = []
    producer = Schedule(
        "Probealarm",
        {"at": ["19:00"], **params},
        publish=received.append,
    )
    return producer, received


def test_triggers_once_at_time(monkeypatch):
    producer, received = _schedule(monkeypatch, _at(MONDAY, "18:59"))

    assert not producer.check(_at(MONDAY, "18:59", 59))
    assert producer.check(_at(MONDAY, "19:00", 0))
    # the same minute again: no second trigger
    assert not producer.check(_at(MONDAY, "19:00", 30))
    assert not producer.check(_at(MONDAY, "19:01"))

    [event] = received
    assert event.name == "Probealarm_trigger"
    assert event.data == {"time": "19:00"}


def test_triggers_again_next_day(monkeypatch):
    producer, received = _schedule(monkeypatch, _at(MONDAY, "18:00"))
    tuesday = MONDAY + datetime.timedelta(days=1)

    assert producer.check(_at(MONDAY, "19:00"))
    assert producer.check(_at(tuesday, "19:00"))
    assert len(received) == 2


def test_weekdays(monkeypatch):
    producer, received = _schedule(
        monkeypatch, _at(MONDAY, "18:00"), weekdays=["mo", "mi"]
    )
    days = [MONDAY + datetime.timedelta(days=i) for i in range(7)]
    triggered = [producer.check(_at(day, "19:00")) for day in days]
    # mo di mi do fr sa so
    assert triggered == [True, False, True, False, False, False, False]


def test_several_times(monkeypatch):
    producer, received = _schedule(
        monkeypatch, _at(MONDAY, "06:00"), at=["07:30", "19:00"]
    )
    producer.check(_at(MONDAY, "07:30"))
    producer.check(_at(MONDAY, "12:00"))
    producer.check(_at(MONDAY, "19:00"))
    assert [e.data["time"] for e in received] == ["07:30", "19:00"]


def test_no_double_trigger_after_reload(monkeypatch):
    # first instance triggers at 19:00:05 ...
    first, received = _schedule(monkeypatch, _at(MONDAY, "18:59"))
    assert first.check(_at(MONDAY, "19:00", 5))
    # ... the configuration is reloaded at 19:00:20: new instance
    second, received2 = _schedule(monkeypatch, _at(MONDAY, "19:00", 20))
    assert not second.check(_at(MONDAY, "19:00", 21))
    assert received2 == []


def test_missed_time_is_not_caught_up(monkeypatch):
    # started after 19:00 (e.g. restart at 19:03)
    producer, received = _schedule(monkeypatch, _at(MONDAY, "19:03"))
    assert not producer.check(_at(MONDAY, "19:03", 1))
    assert received == []


@pytest.mark.parametrize(
    "params",
    [
        {"at": []},
        {"at": ["7:30"]},
        {"at": ["24:00"]},
        {"at": ["19:00"], "weekdays": ["mon"]},
        {"at": ["19:00"], "weekdays": []},
    ],
)
def test_invalid_params(params):
    with pytest.raises(ValidationError):
        Schedule.Params(**params)


def test_clock_warning(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(schedule, "TIMESYNC_DIR", tmp_path)
    _schedule(monkeypatch, _at(MONDAY, "12:00"))
    assert "clock is not synchronized" in caplog.text

    caplog.clear()
    (tmp_path / "synchronized").touch()
    _schedule(monkeypatch, _at(MONDAY, "12:00"))
    assert "clock is not synchronized" not in caplog.text


def test_in_configuration():
    raw = {
        "version": 2,
        "producers": [
            {"name": "Probealarm", "type": "schedule",
             "params": {"at": ["19:00"], "weekdays": ["mo"]}},
        ],
        "consumers": [{"name": "Log", "type": "generic-printout"}],
        "routes": [
            {"producer": "Probealarm", "event": "trigger",
             "actions": [{"consumer": "Log"}]},
        ],
    }
    cfg = config.validate(raw)
    assert cfg.routes[0].event == "trigger"
