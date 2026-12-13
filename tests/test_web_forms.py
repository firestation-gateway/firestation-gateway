import pytest

from firestation_gateway import registry
from firestation_gateway.config import SecretRef
from firestation_gateway.consumers import Connect, GenericOutput, Tetracontrol
from firestation_gateway.producers import GenericInput
from firestation_gateway.web import forms, texts


def _fields(model, values=None, kind="consumers", type_name="tetracontrol", part="params", prefix="params."):
    return forms.build_fields(
        model.model_json_schema(),
        texts.field_texts(kind, type_name, part),
        values,
        input_prefix=prefix,
    )


def _by_name(fields):
    result = {}
    for field in fields:
        result[field.name] = field
        result.update(_by_name(field.children))
    return result


def test_field_kinds():
    fields = _by_name(_fields(Tetracontrol.Params))
    assert fields["url"].kind == "text"
    assert fields["url"].required
    assert fields["token"].kind == "secret"
    assert fields["testmode"].kind == "bool"
    assert fields["retries"].kind == "integer"
    assert fields["retries"].maximum == 5
    assert fields["retry_delay"].kind == "number"
    assert fields["url"].help.startswith("Adresse des TETRAcontrol")

    action = _by_name(_fields(Tetracontrol.Action, part="action"))
    assert action["type"].kind == "select"
    assert action["type"].options == ["callout", "normal"]
    assert action["dest"].kind == "digits"

    connect = _by_name(_fields(Connect.Action, type_name="connect", part="action"))
    assert connect["address"].kind == "group"
    assert connect["address.zipcode"].input_name == "params.address.zipcode"
    assert connect["properties"].kind == "yaml"


def test_every_builtin_field_has_a_help_text():
    for kind, plugins in (("producers", registry.producers), ("consumers", registry.consumers)):
        for type_name, cls in plugins.plugins.items():
            parts = [("params", cls.Params)]
            if kind == "consumers":
                parts.append(("action", cls.Action))
            for part, model in parts:
                fields = forms.build_fields(
                    model.model_json_schema(), texts.field_texts(kind, type_name, part)
                )
                for field in _by_name(fields).values():
                    assert field.help, f"{kind}.{type_name}.{part}.{field.name}"


def test_parse_types():
    fields = _fields(GenericInput.Params, kind="producers", type_name="generic-input")
    params, errors = forms.parse_form(
        fields,
        {
            "params.line": "17",
            "params.bias": "pull_up",
            "params.time_alarm": "5000",
            "params.time_debounce": "",  # empty: default
            "params.path": "  ",
            # active_low not checked: false (default true)
        },
    )
    assert errors == {}
    assert params == {
        "line": 17,
        "bias": "pull_up",
        "time_alarm": 5000,
        "active_low": False,
    }


def test_bool_default_is_left_out():
    fields = _fields(GenericOutput.Action, kind="consumers", type_name="generic-output", part="action")
    params, _ = forms.parse_form(fields, {"params.enabled": "on"})
    assert params == {}  # enabled true and value false are the defaults
    params, _ = forms.parse_form(fields, {"params.value": "on"})
    assert params == {"enabled": False, "value": True}


def test_parse_secret():
    fields = _fields(Tetracontrol.Params)
    params, _ = forms.parse_form(fields, {"params.token": "tc_token"})
    assert params["token"] == SecretRef("tc_token")

    # a value written directly in the file is kept
    params, _ = forms.parse_form(
        fields, {"params.token": forms.KEEP_VALUE}, original={"token": "plain"}
    )
    assert params["token"] == "plain"


def test_secret_display():
    fields = _by_name(_fields(Tetracontrol.Params, {"token": SecretRef("tc")}))
    assert fields["token"].value == "tc"
    fields = _by_name(_fields(Tetracontrol.Params, {"token": "plain"}))
    assert fields["token"].value == forms.KEEP_VALUE


def test_parse_group_and_yaml():
    fields = _fields(Connect.Action, type_name="connect", part="action")
    params, errors = forms.parse_form(
        fields,
        {
            "params.address.city": "Dresden",
            "params.address.zipcode": "01234",
            "params.properties": "- {Key: Achtung, Value: Text}",
            "params.enabled": "on",
        },
    )
    assert errors == {}
    assert params == {
        "address": {"zipcode": "01234", "city": "Dresden"},
        "properties": [{"Key": "Achtung", "Value": "Text"}],
    }

    _, errors = forms.parse_form(fields, {"params.properties": "[unclosed"})
    assert errors == {"properties": "Kein gültiges YAML."}


def test_empty_group_is_left_out():
    fields = _fields(Connect.Action, type_name="connect", part="action")
    params, _ = forms.parse_form(fields, {"params.enabled": "on"})
    assert "address" not in params


@pytest.mark.parametrize(
    "form, field, message",
    [
        ({"params.url": "x", "params.retries": "abc"}, "retries", "Ganzzahl"),
        ({"params.url": "x", "params.retries": "9"}, "retries", "Höchstens 5"),
        ({"params.retries": "1"}, "url", "Pflichtfeld"),
    ],
)
def test_validation_errors(form, field, message):
    fields = _fields(Tetracontrol.Params)
    form = {"params.token": "tc", **form}
    params, _ = forms.parse_form(fields, form)
    errors = forms.validation_errors(Tetracontrol.Params, params, fields, {"tc": "x"})
    assert message in errors[field]


def test_validation_error_of_digits():
    fields = _fields(Tetracontrol.Action, part="action")
    params, _ = forms.parse_form(
        fields, {"params.dest": "12a", "params.enabled": "on"}
    )
    errors = forms.validation_errors(Tetracontrol.Action, params, fields)
    assert errors["dest"] == "Nur Ziffern erlaubt."


def test_connect_ric_is_free_text():
    fields = _fields(Connect.Action, type_name="connect", part="action")
    assert _by_name(fields)["ric"].kind == "text"
    params, _ = forms.parse_form(
        fields,
        {
            "params.ric": "1231234_23",
            "params.keyword": "F-RWM",
            "params.enabled": "on",
        },
    )
    assert params["ric"] == "1231234_23"
    assert not forms.validation_errors(Connect.Action, params, fields)


def test_connect_required_fields():
    fields = _fields(Connect.Action, type_name="connect", part="action")
    assert _by_name(fields)["keyword"].required

    errors = forms.validation_errors(
        Connect.Action, {"address": {"street": "Teststr."}}, fields
    )
    assert errors == {"keyword": "Pflichtfeld.", "address.city": "Pflichtfeld."}
