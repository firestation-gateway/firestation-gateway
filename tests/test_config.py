import copy
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner
from pyee import EventEmitter

import firestation_gateway
from firestation_gateway import config, core

EXAMPLE_FILE = (
    Path(firestation_gateway.__file__).parent / core.CONFIG_EXAMPLE_FILE
)


@pytest.fixture
def example():
    return yaml.safe_load(EXAMPLE_FILE.read_text(encoding="utf-8"))


def _errors(raw):
    with pytest.raises(config.ConfigError) as exc:
        config.validate(raw)
    return exc.value.errors


def test_example_config_builds():
    cfg = config.load(EXAMPLE_FILE)
    emitter = EventEmitter()

    consumers = [spec.create(emitter) for spec in cfg.consumers]
    producers = [spec.create(emitter) for spec in cfg.producers]

    assert [c.name for c in consumers] == ["Tetracontrol", "Connect"]
    assert [p.name for p in producers] == ["Input1", "RWM"]


def test_unknown_type(example):
    example["consumers"][0]["type"] = "tetracontrl"
    errors = _errors(example)
    assert len(errors) == 1
    assert "unknown consumer type 'tetracontrl'" in errors[0]
    assert "tetracontrol" in errors[0]


def test_event_typo_is_detected(example):
    events = example["consumers"][0]["events"]
    events["RMW_alarm"] = events.pop("RWM_alarm")
    errors = _errors(example)
    assert errors == [
        "consumers[0] 'Tetracontrol'.events.RMW_alarm: event is not emitted "
        "by any producer (available: Input1_alarm, Input1_idle, RWM_alarm, "
        "RWM_idle, RWM_selftest)"
    ]


def test_unknown_producer_event(example):
    example["producers"][1]["events"]["alarn"] = None
    errors = _errors(example)
    assert errors[0].startswith("producers[1] 'RWM'.events.alarn:")


def test_duplicate_name(example):
    example["producers"].append(copy.deepcopy(example["producers"][1]))
    errors = _errors(example)
    assert errors == ["producers[2] 'RWM': name is used more than once"]


def test_all_errors_are_collected(example):
    example["producers"][0]["params"]["line"] = "abc"
    example["consumers"][0]["events"]["RWM_alarm"]["dest"] = 0
    example["consumers"][1]["params"]["tokn"] = "x"
    errors = _errors(example)
    assert len(errors) == 3
    assert errors[0].startswith("producers[0] 'Input1'.params.line:")
    assert errors[1].startswith(
        "consumers[0] 'Tetracontrol'.events.RWM_alarm.dest:"
    )
    assert "put the value in quotes" in errors[1]
    assert errors[2].startswith("consumers[1] 'Connect'.params.tokn:")


def test_unknown_top_level_key(example):
    example["consumer"] = []
    errors = _errors(example)
    assert errors[0].startswith("config.consumer:")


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
