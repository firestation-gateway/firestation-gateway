from pathlib import Path

import pytest
import yaml
from pyee import EventEmitter

import firestation_gateway
from firestation_gateway import core, registry
from firestation_gateway.plugin import Consumer, Producer


class FakeEntryPoint:
    def __init__(self, name, obj=None, error=None):
        self.name = name
        self.value = f"fake_module:{name}"
        self._obj = obj
        self._error = error

    def load(self):
        if self._error:
            raise self._error
        return self._obj


class ExternalProducer(Producer):
    type = "external-input"
    events = ("alarm",)


class ExternalConsumer(Consumer):
    type = "external-output"


def _registry(monkeypatch, eps, base=Producer, builtins=()):
    monkeypatch.setattr(registry, "entry_points", lambda group: eps)
    return registry.Registry("test.group", base, list(builtins))


def test_builtin_types():
    assert registry.producers.types() == ["generic-input", "genius"]
    assert registry.consumers.types() == [
        "connect",
        "generic-output",
        "generic-printout",
        "tetracontrol",
    ]


def test_external_plugin_is_loaded(monkeypatch):
    reg = _registry(monkeypatch, [FakeEntryPoint("ext", ExternalProducer)])
    assert reg.get("ext") is ExternalProducer


def test_broken_plugin_is_skipped(monkeypatch):
    reg = _registry(
        monkeypatch,
        [
            FakeEntryPoint("broken", error=ImportError("missing dependency")),
            FakeEntryPoint("ext", ExternalProducer),
        ],
    )
    assert reg.types() == ["ext"]


def test_plugin_with_wrong_base_is_skipped(monkeypatch):
    reg = _registry(monkeypatch, [FakeEntryPoint("ext", ExternalConsumer)])
    assert reg.get("ext") is None


def test_plugin_cannot_replace_builtin(monkeypatch):
    reg = _registry(
        monkeypatch,
        [FakeEntryPoint("genius", ExternalProducer)],
        builtins=[registry.producers.get("genius")],
    )
    assert reg.get("genius") is registry.producers.get("genius")


@pytest.fixture
def example_config():
    path = Path(firestation_gateway.__file__).parent / core.CONFIG_EXAMPLE_FILE
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_example_config_builds(example_config):
    emitter = EventEmitter()
    consumers = core.consumer_setup(example_config, emitter)
    producers = core.producer_setup(example_config, emitter)

    assert [c.name for c in consumers] == ["Tetracontrol", "Connect"]
    assert [p.name for p in producers] == ["Input1", "RWM"]
