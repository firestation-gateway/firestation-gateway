import pytest
from pydantic import ValidationError

from firestation_gateway.consumers import Connect, Tetracontrol
from firestation_gateway.producers import GenericInput, Genius


def test_digit_string_rejects_yaml_number():
    with pytest.raises(ValidationError, match="put the value in quotes"):
        Tetracontrol.Action(dest=0, text="t")


def test_digit_string_keeps_leading_zeros():
    action = Tetracontrol.Action(dest="0012345", text="t")
    assert action.dest == "0012345"


def test_digit_string_rejects_non_digits():
    with pytest.raises(ValidationError):
        Tetracontrol.Action(dest="12a", text="t")


def test_unknown_key_is_rejected():
    with pytest.raises(ValidationError, match="Extra inputs"):
        Tetracontrol.Action(dest="1", text="t", dset="2")


def test_tetracontrol_type_is_checked():
    with pytest.raises(ValidationError):
        Tetracontrol.Action(dest="1", text="t", type="calout")


def test_token_is_hidden():
    params = Tetracontrol.Params(url="http://x", token="SECRET")
    assert "SECRET" not in repr(params)
    assert params.token.get_secret_value() == "SECRET"


def test_connect_zipcode_and_housenumber():
    action = Connect.Action(
        keyword="F-RWM",
        address={"housenumber": 12, "zipcode": "01234", "city": "Dresden"}
    )
    assert action.address.housenumber == "12"
    assert action.address.zipcode == "01234"
    with pytest.raises(ValidationError, match="put the value in quotes"):
        Connect.Action(
            keyword="F-RWM", address={"zipcode": 1234, "city": "Dresden"}
        )


def test_input_line_is_required():
    # a missing line must not silently fall back to simulation
    with pytest.raises(ValidationError):
        Genius.Params()
    with pytest.raises(ValidationError):
        GenericInput.Params(time_alarm=1000)


def test_input_bias_disable_allowed():
    params = GenericInput.Params(line=-1, time_alarm=1000, bias="disable")
    assert params.bias == "disable"


def test_json_schema_has_descriptions():
    schema = Tetracontrol.Action.model_json_schema()
    assert schema["properties"]["dest"]["description"]
    assert "dest" in schema["required"]


def test_json_schema_has_digit_pattern():
    schema = Tetracontrol.Action.model_json_schema()
    assert schema["properties"]["dest"]["pattern"] == r"^\d+$"
