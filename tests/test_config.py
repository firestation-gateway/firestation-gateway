import copy
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

import firestation_gateway
from firestation_gateway import config, core
from firestation_gateway.router import Router

EXAMPLE_FILE = (
    Path(firestation_gateway.__file__).parent / core.CONFIG_EXAMPLE_FILE
)
V1_FILE = Path(__file__).parent / "data" / "config_v1.yaml"


@pytest.fixture
def example():
    return yaml.safe_load(EXAMPLE_FILE.read_text(encoding="utf-8"))


@pytest.fixture
def example_v1():
    return yaml.safe_load(V1_FILE.read_text(encoding="utf-8"))


def _errors(raw):
    with pytest.raises(config.ConfigError) as exc:
        config.validate(raw)
    return exc.value.errors


def _build(cfg):
    consumers = [spec.create() for spec in cfg.consumers]
    router = Router(cfg.routes, {c.name: c for c in consumers})
    producers = [spec.create(publish=router.publish) for spec in cfg.producers]
    return producers, consumers


def test_example_config_builds():
    cfg = config.load(EXAMPLE_FILE)
    producers, consumers = _build(cfg)

    assert cfg.version == 2
    assert [c.name for c in consumers] == ["Tetracontrol", "Connect"]
    assert [p.name for p in producers] == ["Input1", "RWM"]
    assert [(r.producer, r.event, len(r.actions)) for r in cfg.routes] == [
        ("RWM", "alarm", 2),
        ("RWM", "selftest", 1),
        ("RWM", "idle", 1),
    ]


def test_v1_is_converted_like_example():
    cfg_v1 = config.load(V1_FILE)
    cfg_v2 = config.load(EXAMPLE_FILE)

    assert cfg_v1.version == 1
    # v1 has no route descriptions
    assert [(r.producer, r.event, r.actions) for r in cfg_v1.routes] == [
        (r.producer, r.event, r.actions) for r in cfg_v2.routes
    ]
    assert [s.params for s in cfg_v1.producers] == [
        s.params for s in cfg_v2.producers
    ]
    assert [s.params for s in cfg_v1.consumers] == [
        s.params for s in cfg_v2.consumers
    ]


def test_unknown_type(example):
    example["consumers"][0]["type"] = "tetracontrl"
    errors = _errors(example)
    # routes using the invalid consumer do not cause further errors
    assert len(errors) == 1
    assert "unknown consumer type 'tetracontrl'" in errors[0]
    assert "tetracontrol" in errors[0]


def test_unknown_producer_in_route(example):
    example["routes"][0]["producer"] = "RMW"
    errors = _errors(example)
    assert errors == [
        "routes[0] 'RMW.alarm'.producer: unknown producer 'RMW' "
        "(available: Input1, RWM)"
    ]


def test_consumer_is_no_producer(example):
    example["routes"][0]["producer"] = "Tetracontrol"
    errors = _errors(example)
    assert "unknown producer 'Tetracontrol'" in errors[0]


def test_unknown_event_in_route(example):
    example["routes"][1]["event"] = "alarn"
    errors = _errors(example)
    assert errors == [
        "routes[1] 'RWM.alarn'.event: unknown event 'alarn' of producer "
        "'RWM' (available: alarm, selftest, idle)"
    ]


def test_unknown_consumer_in_route(example):
    example["routes"][0]["actions"][1]["consumer"] = "Conect"
    errors = _errors(example)
    assert errors[0].startswith(
        "routes[0] 'RWM.alarm'.actions[1].consumer: unknown consumer 'Conect'"
    )


def test_route_needs_actions(example):
    example["routes"][0]["actions"] = []
    errors = _errors(example)
    assert errors[0].startswith("config.routes.0.actions:")


def test_duplicate_name(example):
    example["producers"].append(copy.deepcopy(example["producers"][1]))
    errors = _errors(example)
    assert errors == ["producers[2] 'RWM': name is used more than once"]


def _gpio_example(example, lines):
    """Example with GPIO lines: Input1, RWM (producers), Ausgang."""
    example = copy.deepcopy(example)
    example["producers"][0]["params"]["line"] = lines[0]
    example["producers"][1]["params"]["line"] = lines[1]
    example["consumers"].append(
        {"name": "Ausgang", "type": "generic-output", "params": {"line": lines[2]}}
    )
    return example


def test_gpio_line_used_twice(example):
    # a GPIO line can be opened only once: the gateway would not start
    # ("Device or resource busy"), e.g. after a reboot. The message names
    # all users, whichever was edited last.
    assert _errors(_gpio_example(example, [17, 17, 23])) == [
        "producers[0] 'Input1'.params: GPIO line 17 of /dev/gpiochip0 is "
        "used by more than one plugin: producer 'Input1', producer 'RWM'"
    ]
    assert _errors(_gpio_example(example, [17, 23, 23])) == [
        "producers[1] 'RWM'.params: GPIO line 23 of /dev/gpiochip0 is "
        "used by more than one plugin: producer 'RWM', consumer 'Ausgang'"
    ]
    # three users: one message
    assert _errors(_gpio_example(example, [5, 5, 5])) == [
        "producers[0] 'Input1'.params: GPIO line 5 of /dev/gpiochip0 is "
        "used by more than one plugin: producer 'Input1', producer 'RWM', "
        "consumer 'Ausgang'"
    ]


def test_gpio_line_used_twice_with_another_spelling_of_the_path(example):
    example = _gpio_example(example, [17, 17, 23])
    example["producers"][1]["params"]["path"] = "/dev//gpiochip0"
    assert len(_errors(example)) == 1


def test_gpio_lines_which_do_not_conflict(example):
    # simulated inputs (-1) do not open a line
    config.validate(_gpio_example(example, [-1, -1, 23]))
    # same line number of another chip
    example = _gpio_example(example, [17, 17, 24])
    example["producers"][1]["params"]["path"] = "/dev/gpiochip1"
    config.validate(example)


def test_all_errors_are_collected(example):
    example["producers"][0]["params"]["line"] = "abc"
    example["routes"][0]["actions"][0]["params"]["dest"] = 0
    example["consumers"][1]["params"]["tokn"] = "x"
    errors = _errors(example)
    assert len(errors) == 3
    assert errors[0].startswith("producers[0] 'Input1'.params.line:")
    assert errors[1].startswith("consumers[1] 'Connect'.params.tokn:")
    assert errors[2].startswith(
        "routes[0] 'RWM.alarm'.actions[0].params.dest:"
    )
    assert "put the value in quotes" in errors[2]


def test_unknown_top_level_key(example):
    example["consumer"] = []
    errors = _errors(example)
    assert errors[0].startswith("config.consumer:")


def test_unsupported_version(example):
    example["version"] = 3
    errors = _errors(example)
    assert errors[0].startswith("config.version:")


def test_v1_errors_refer_to_original_location(example_v1):
    events = example_v1["consumers"][0]["events"]
    events["RMW_alarm"] = events.pop("RWM_alarm")
    errors = _errors(example_v1)
    assert errors == [
        "consumers[0] 'Tetracontrol'.events.RMW_alarm: event is not emitted "
        "by any producer (available: Input1_alarm, Input1_idle, RWM_alarm, "
        "RWM_idle, RWM_selftest)"
    ]

    events["RWM_alarm"] = events.pop("RMW_alarm")
    events["RWM_idle"]["dest"] = 0
    errors = _errors(example_v1)
    assert len(errors) == 1
    assert errors[0].startswith(
        "consumers[0] 'Tetracontrol'.events.RWM_idle.dest:"
    )


def test_v1_shared_event_locations(example_v1):
    # both consumers react on RWM_alarm, the second has an error
    example_v1["consumers"][1]["events"]["RWM_alarm"]["ric"] = 1
    errors = _errors(example_v1)
    assert len(errors) == 1
    assert errors[0].startswith(
        "consumers[1] 'Connect'.events.RWM_alarm.ric:"
    )


def test_v1_unknown_producer_type(example_v1):
    example_v1["producers"][1]["type"] = "genus"
    errors = _errors(example_v1)
    assert len(errors) == 1
    assert "unknown producer type 'genus'" in errors[0]


def test_load_missing_file(tmp_path):
    with pytest.raises(config.ConfigError, match="No such file"):
        config.load(tmp_path / "missing.yaml")


def test_load_invalid_yaml(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("producers: [", encoding="utf-8")
    with pytest.raises(config.ConfigError, match="invalid YAML"):
        config.load(path)


def test_cli_check_config(tmp_path, example):
    runner = CliRunner()
    result = runner.invoke(
        core.main, ["--check-config", "--config", str(EXAMPLE_FILE)]
    )
    assert result.exit_code == 0
    assert "OK" in result.output

    example["consumers"][0]["type"] = "foo"
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(example), encoding="utf-8")
    result = runner.invoke(core.main, ["--check-config", "--config", str(path)])
    assert result.exit_code == 1
    assert "unknown consumer type 'foo'" in result.output
