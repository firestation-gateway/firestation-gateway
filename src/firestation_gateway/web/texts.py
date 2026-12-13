"""German texts of the plugin types and parameters (texts_de.yaml)."""

import functools
from pathlib import Path
from typing import Any

import yaml

TEXTS_FILE = Path(__file__).parent / "texts_de.yaml"


@functools.cache
def _texts() -> dict[str, Any]:
    return yaml.safe_load(TEXTS_FILE.read_text(encoding="utf-8"))


def type_texts(kind: str, type_name: str) -> dict[str, Any]:
    """Texts of a type. kind: 'producers' or 'consumers'."""
    return _texts().get(kind, {}).get(type_name) or {}


def description(kind: str, type_name: str) -> str:
    return str(type_texts(kind, type_name).get("description", "")).strip()


def event_text(type_name: str, event: str) -> str:
    events = type_texts("producers", type_name).get("events") or {}
    return str(events.get(event, "")).strip()


def field_texts(kind: str, type_name: str, part: str) -> dict[str, str]:
    """Texts of the parameters. part: 'params' or 'action'."""
    common = _texts().get("common", {}).get(part) or {}
    own = type_texts(kind, type_name).get(part) or {}
    return {**common, **own}
