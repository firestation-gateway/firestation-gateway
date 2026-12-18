"""HTML forms generated from the JSON schema of plugin parameters.

build_fields() describes the form fields of a schema, parse_form() turns
the submitted form back into parameters. Nested objects (e.g. the address
of connect) become groups with dotted names ("address.city"), lists and
free objects are edited as YAML.
"""

import dataclasses
import json
from collections.abc import Mapping
from typing import Any, Optional

import yaml
from pydantic import BaseModel, ValidationError

from ..config import SecretRef
from ..plugin import DIGITS_PATTERN, TIME_OF_DAY_PATTERN

# value of the secret select: keep the value written directly in the file
KEEP_VALUE = "__keep__"


class InvalidYaml(str):
    """Text of a YAML field which cannot be parsed.

    Kept in the parameters to show it again with the error; the error of
    parse_form() prevents saving it.
    """


@dataclasses.dataclass
class Field:
    """A form field."""

    # dotted name of the parameter, e.g. "address.city"
    name: str
    # name of the form input, e.g. "params.address.city"
    input_name: str
    # text, digits, integer, number, bool, select, secret, yaml, group
    kind: str
    required: bool = False
    default: Any = None
    help: str = ""
    options: list[str] = dataclasses.field(default_factory=list)
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    # must be quoted in the YAML file (identifiers like ISSI, RIC)
    quoted: bool = False
    # current value as shown in the form
    value: Any = None
    error: str = ""
    children: list["Field"] = dataclasses.field(default_factory=list)


def _resolve(prop: dict[str, Any], defs: dict[str, Any]) -> dict[str, Any]:
    """Resolve $ref and Optional (anyOf with null) of a property."""
    if "anyOf" in prop:
        options = [p for p in prop["anyOf"] if p.get("type") != "null"]
        if len(options) == 1:
            rest = {k: v for k, v in prop.items() if k != "anyOf"}
            prop = {**options[0], **rest}
    if "$ref" in prop:
        name = prop["$ref"].rsplit("/", 1)[-1]
        rest = {k: v for k, v in prop.items() if k != "$ref"}
        prop = {**defs[name], **rest}
    return prop


def _kind(prop: dict[str, Any]) -> str:
    if prop.get("format") == "password":
        return "secret"
    if "enum" in prop:
        return "select"
    type_ = prop.get("type")
    if type_ == "boolean":
        return "bool"
    if type_ in ("integer", "number"):
        return type_
    if type_ == "string":
        return "digits" if prop.get("pattern") == DIGITS_PATTERN else "text"
    if type_ == "object" and "properties" in prop:
        return "group"
    return "yaml"


def _display(kind: str, value: Any) -> Any:
    if value is None:
        return None
    if kind == "yaml":
        if isinstance(value, InvalidYaml):
            return str(value)
        if isinstance(value, list) and all(
            isinstance(item, (str, int, float, bool)) for item in value
        ):
            # one line with all texts quoted, as in the help texts. Block
            # style quotes only what YAML would misread ('19:00', not
            # 07:30), which looks arbitrary and invites removing quotes.
            return json.dumps(value, ensure_ascii=False)
        return yaml.safe_dump(value, allow_unicode=True, sort_keys=False)
    if kind == "secret":
        return value.name if isinstance(value, SecretRef) else KEEP_VALUE
    return value


def build_fields(
    schema: dict[str, Any],
    texts: dict[str, str],
    values: Optional[Mapping[str, Any]] = None,
    errors: Optional[Mapping[str, str]] = None,
    input_prefix: str = "params.",
    _defs: Optional[dict[str, Any]] = None,
    _prefix: str = "",
) -> list[Field]:
    """Describe the form fields of a schema with the current values."""
    values = values or {}
    errors = errors or {}
    defs = _defs if _defs is not None else schema.get("$defs", {})
    required = set(schema.get("required", []))
    fields = []
    for key, prop in schema.get("properties", {}).items():
        prop = _resolve(prop, defs)
        name = f"{_prefix}{key}"
        kind = _kind(prop)
        field = Field(
            name=name,
            input_name=f"{input_prefix}{name}",
            kind=kind,
            required=key in required,
            default=prop.get("default"),
            help=str(texts.get(name, "")).strip(),
            options=list(prop.get("enum", [])),
            minimum=prop.get("minimum"),
            maximum=prop.get("maximum"),
            quoted=bool(prop.get("x-quoted")),
            value=_display(kind, values.get(key)),
            error=errors.get(name, ""),
        )
        if kind == "group":
            field.children = build_fields(
                prop,
                texts,
                values.get(key) or {},
                errors,
                input_prefix,
                defs,
                f"{name}.",
            )
        fields.append(field)
    return fields


def parse_form(
    fields: list[Field],
    form: Mapping[str, Any],
    original: Optional[Mapping[str, Any]] = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Turn submitted form values into parameters.

    Empty values and booleans equal to their default are left out, so the
    default applies. 'original' are the parameters before editing (for
    secrets kept unchanged). Returns the parameters and errors per field
    which cannot be converted (e.g. invalid YAML).
    """
    original = original or {}
    params: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for field in fields:
        key = field.name.rsplit(".", 1)[-1]
        if field.kind == "group":
            value, child_errors = parse_form(
                field.children, form, original.get(key) or {}
            )
            errors.update(child_errors)
            if value:
                params[key] = value
            continue
        if field.kind == "bool":
            value = form.get(field.input_name) == "on"
            if value != (field.default or False) or field.required:
                params[key] = value
            continue

        text = str(form.get(field.input_name, "")).strip()
        if not text:
            continue
        if field.kind == "secret":
            params[key] = (
                original.get(key) if text == KEEP_VALUE else SecretRef(text)
            )
        elif field.kind == "integer":
            params[key] = _number(text, int)
        elif field.kind == "number":
            params[key] = _number(text, float)
        elif field.kind == "yaml":
            try:
                params[key] = yaml.safe_load(text)
            except yaml.YAMLError:
                params[key] = InvalidYaml(text)
                errors[field.name] = "Kein gültiges YAML."
        elif field.quoted:
            params[key] = _unquote(text)
        else:
            params[key] = text
    return params, errors


def _unquote(text: str) -> str:
    """Remove quotes around a value, copied from the YAML documentation.

    The form input is text anyway, the quotes would become part of it.
    """
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1].strip()
    return text


def _number(text: str, type_: type) -> Any:
    try:
        return type_(text.replace(",", "."))
    except ValueError:
        # keep the text, the validation reports the error
        return text


# German messages for the common pydantic error types
_MESSAGES = {
    "missing": "Pflichtfeld.",
    "string_too_short": "Pflichtfeld.",
    "int_parsing": "Bitte eine Ganzzahl eingeben.",
    "int_from_float": "Bitte eine Ganzzahl eingeben.",
    "float_parsing": "Bitte eine Zahl eingeben.",
    "bool_parsing": "Bitte ja oder nein wählen.",
    "literal_error": "Ungültiger Wert.",
    "enum": "Ungültiger Wert.",
    "list_type": "Bitte eine Liste angeben.",
    "dict_type": "Bitte ein Objekt angeben.",
    "string_type": "Bitte einen Text angeben.",
}

# messages of string_pattern_mismatch per pattern
_PATTERN_MESSAGES = {
    DIGITS_PATTERN: "Nur Ziffern erlaubt.",
    TIME_OF_DAY_PATTERN: (
        'Uhrzeit im Format HH:MM in Anführungszeichen, z. B. "10:05".'
    ),
}


def error_message(err: Mapping[str, Any]) -> str:
    """German message of a pydantic error (English if unknown)."""
    ctx = err.get("ctx") or {}
    if err["type"] == "greater_than_equal":
        return f"Mindestens {ctx.get('ge')}."
    if err["type"] == "less_than_equal":
        return f"Höchstens {ctx.get('le')}."
    if err["type"] == "string_pattern_mismatch":
        return _PATTERN_MESSAGES.get(ctx.get("pattern"), "Ungültiges Format.")
    return _MESSAGES.get(err["type"], err["msg"])


def field_names(fields: list[Field]) -> set[str]:
    names = set()
    for field in fields:
        names.add(field.name)
        names.update(field_names(field.children))
    return names


def validation_errors(
    model: type[BaseModel],
    params: dict[str, Any],
    fields: list[Field],
    secrets: Optional[Mapping[str, Any]] = None,
) -> dict[str, str]:
    """Validate parameters with a model, return the errors per field.

    Secret references are replaced by the secret values (or a dummy if
    the secret does not exist, this is reported separately). Invalid YAML
    is left out, parse_form() already reported it.
    """
    names = field_names(fields)
    invalid = {
        key for key, value in params.items() if isinstance(value, InvalidYaml)
    }
    resolved = {
        key: (
            (secrets or {}).get(value.name, "x")
            if isinstance(value, SecretRef)
            else value
        )
        for key, value in params.items()
        if key not in invalid
    }
    try:
        model.model_validate(resolved)
    except ValidationError as e:
        errors: dict[str, str] = {}
        for err in e.errors():
            parts = [str(part) for part in err["loc"]]
            # the longest prefix of the location which is a form field
            name = next(
                (
                    ".".join(parts[:n])
                    for n in range(len(parts), 0, -1)
                    if ".".join(parts[:n]) in names
                ),
                "",
            )
            if name.split(".", 1)[0] not in invalid:
                errors.setdefault(name, error_message(err))
        return errors
    return {}
