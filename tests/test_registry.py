from firestation_gateway import registry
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
    assert registry.producers.types() == ["generic-input", "genius", "schedule"]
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


def test_schema():
    schema = registry.schema()

    genius = schema["producers"]["genius"]
    assert set(genius["events"]) == {"alarm", "selftest", "idle"}
    assert "line" in genius["params"]["required"]

    tetracontrol = schema["consumers"]["tetracontrol"]
    assert "token" in tetracontrol["params"]["properties"]
    assert "dest" in tetracontrol["action"]["required"]
    assert "enabled" in tetracontrol["action"]["properties"]
