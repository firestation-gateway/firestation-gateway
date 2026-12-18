"""Pages of the web front-end to edit the configuration.

Producers, consumers and routes are edited with forms generated from the
parameter schemas (see forms.py), secrets on a separate page. Each change
is saved immediately with ConfigStore: validated, backed up, written and
reloaded by the gateway.
"""

import copy
import dataclasses
import re
import secrets as secrets_module
from typing import Any, Awaitable, Callable, Optional

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.datastructures import UploadFile as StarletteUploadFile

from .. import registry
from ..config import ConfigError, SecretRef, dump_yaml
from . import forms, texts
from .configstore import ConfigStore, ConflictError, Snapshot

# max. size of an uploaded configuration file
MAX_UPLOAD_SIZE = 1_000_000

# names of producers, consumers and secrets
NAME_PATTERN = re.compile(r"^[\w-]+$")
SECRET_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_]+$")

KINDS = {
    "producers": ("Erzeuger", registry.producers),
    "consumers": ("Empfänger", registry.consumers),
}

CONFLICT_MESSAGE = (
    "Die Konfiguration wurde zwischenzeitlich geändert (z. B. auf dem "
    "Gerät). Bitte die Seite neu laden und die Änderung wiederholen."
)


@dataclasses.dataclass
class Ui:
    """Helpers of the application used by the pages."""

    render: Callable[..., HTMLResponse]
    flash: Callable[..., None]
    require_login: Callable[[Request], None]
    check_csrf: Callable[[Request], Awaitable[None]]


# --- helpers ---


def _plugin_class(kind: str, type_name: str) -> Any:
    return KINDS[kind][1].get(type_name)


def _consumer_class(raw: dict[str, Any], name: str) -> Any:
    entry = next((c for c in raw["consumers"] if c["name"] == name), None)
    return registry.consumers.get(entry["type"]) if entry else None


def references(raw: dict[str, Any], kind: str, name: str) -> list[str]:
    """Routes using a producer or consumer, e.g. ['RWM.alarm']."""
    result = []
    for route in raw["routes"]:
        label = f"{route.get('producer')}.{route.get('event')}"
        if kind == "producers" and route.get("producer") == name:
            result.append(label)
        if kind == "consumers" and any(
            action.get("consumer") == name for action in route["actions"]
        ):
            result.append(label)
    return result


def _rename_references(
    raw: dict[str, Any], kind: str, old: str, new: str
) -> None:
    for route in raw["routes"]:
        if kind == "producers" and route.get("producer") == old:
            route["producer"] = new
        if kind == "consumers":
            for action in route["actions"]:
                if action.get("consumer") == old:
                    action["consumer"] = new


def secret_usage(raw: dict[str, Any]) -> dict[str, list[str]]:
    """Locations of all '!secret' references by secret name."""
    usage: dict[str, list[str]] = {}

    def walk(value: Any, location: str) -> None:
        if isinstance(value, SecretRef):
            usage.setdefault(value.name, []).append(location)
        elif isinstance(value, dict):
            for key, item in value.items():
                walk(item, f"{location}.{key}" if location else str(key))
        elif isinstance(value, list):
            for item in value:
                walk(item, location)

    for kind in KINDS:
        for entry in raw[kind]:
            walk(entry.get("params") or {}, entry["name"])
    return usage


def plain_secrets(raw: dict[str, Any]) -> list[str]:
    """Secret parameters written directly in the configuration."""
    result = []
    for kind in KINDS:
        for entry in raw[kind]:
            cls = _plugin_class(kind, entry["type"])
            if cls is None:
                continue
            params = entry.get("params") or {}
            fields = forms.build_fields(cls.Params.model_json_schema(), {})
            for field in fields:
                value = params.get(field.name)
                if field.kind == "secret" and value is not None:
                    if not isinstance(value, SecretRef):
                        result.append(f"{entry['name']}.{field.name}")
    return result


def _secret_fields(model: Any) -> set[str]:
    fields = forms.build_fields(model.model_json_schema(), {})
    return {field.name for field in fields if field.kind == "secret"}


def _show_params(params: Optional[dict], secret_fields: set[str]) -> str:
    """Short text of parameters for lists, secrets are not shown."""
    parts = []
    for key, value in (params or {}).items():
        if isinstance(value, SecretRef):
            text = f"!secret {value.name}"
        elif key in secret_fields:
            text = "********"
        else:
            text = str(value)
        parts.append(f"{key}: {text}")
    return ", ".join(parts)


def show_plugin_params(kind: str, entry: dict[str, Any]) -> str:
    cls = _plugin_class(kind, entry.get("type", ""))
    secret = _secret_fields(cls.Params) if cls else set()
    return _show_params(entry.get("params"), secret)


def show_action_params(raw: dict[str, Any], action: dict[str, Any]) -> str:
    cls = _consumer_class(raw, action.get("consumer", ""))
    secret = _secret_fields(cls.Action) if cls else set()
    params = {
        k: v for k, v in (action.get("params") or {}).items() if k != "enabled"
    }
    return _show_params(params, secret)


def dump_masked(raw: dict[str, Any]) -> str:
    """YAML of the configuration with secret parameters masked."""
    masked = copy.deepcopy(raw)
    for kind in KINDS:
        for entry in masked[kind]:
            cls = _plugin_class(kind, entry["type"])
            params = entry.get("params") or {}
            for name in _secret_fields(cls.Params) if cls else ():
                value = params.get(name)
                if value is not None and not isinstance(value, SecretRef):
                    params[name] = "********"
    return dump_yaml(masked)


def _new_prefix() -> str:
    return f"actions-{secrets_module.token_hex(4)}"


def _action_block(
    raw: dict[str, Any],
    prefix: str,
    consumer: str,
    params: Optional[dict[str, Any]] = None,
    errors: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    cls = _consumer_class(raw, consumer)
    fields = []
    if cls is not None:
        type_name = cls.type
        fields = forms.build_fields(
            cls.Action.model_json_schema(),
            texts.field_texts("consumers", type_name, "action"),
            params,
            errors,
            input_prefix=f"{prefix}.params.",
        )
    return {"prefix": prefix, "consumer": consumer, "fields": fields}


def _events(raw: dict[str, Any], producer: str) -> list[tuple[str, str]]:
    entry = next((p for p in raw["producers"] if p["name"] == producer), None)
    cls = registry.producers.get(entry["type"]) if entry else None
    if cls is None:
        return []
    return [(event, texts.event_text(cls.type, event)) for event in cls.events]


def add_config_routes(app: FastAPI, ui: Ui, store: ConfigStore) -> None:
    """Add the pages to edit the configuration."""

    def load(request: Request) -> Optional[Snapshot]:
        try:
            return store.load()
        except ConfigError as e:
            ui.flash(
                request,
                "Die Konfiguration kann nicht gelesen werden: "
                + "; ".join(e.errors),
                ok=False,
            )
            return None

    def save(
        request: Request,
        raw: dict[str, Any],
        revision: str,
        secrets: Optional[dict[str, Any]] = None,
    ) -> list[str]:
        """Save, return the errors (empty on success)."""
        try:
            message = store.save(raw, revision, secrets)
        except ConflictError:
            return [CONFLICT_MESSAGE]
        except ConfigError as e:
            return e.errors
        ui.flash(request, message)
        return []

    def redirect(url: str = "/config") -> RedirectResponse:
        return RedirectResponse(url, status_code=303)

    # --- overview ---

    @app.get("/config", response_class=HTMLResponse)
    async def overview(request: Request):
        ui.require_login(request)
        snapshot = load(request)
        return ui.render(
            request,
            "config.html",
            snapshot=snapshot,
            plain=plain_secrets(snapshot.raw) if snapshot else [],
            show_plugin=show_plugin_params,
            show_action=show_action_params,
        )

    # --- producers and consumers ---

    def plugin_form(
        request: Request,
        snapshot: Snapshot,
        kind: str,
        index: Optional[int],
        type_name: str,
        name: str,
        params: Optional[dict[str, Any]] = None,
        field_errors: Optional[dict[str, str]] = None,
        errors: Optional[list[str]] = None,
        revision: Optional[str] = None,
    ) -> HTMLResponse:
        cls = _plugin_class(kind, type_name)
        fields = forms.build_fields(
            cls.Params.model_json_schema(),
            texts.field_texts(kind, type_name, "params"),
            params,
            field_errors,
        )
        events = []
        if kind == "producers":
            events = [
                (event, texts.event_text(type_name, event))
                for event in cls.events
            ]
        return ui.render(
            request,
            "plugin_form.html",
            page="config",
            kind=kind,
            kind_label=KINDS[kind][0],
            index=index,
            type_name=type_name,
            type_description=texts.description(kind, type_name),
            name=name,
            name_error=(field_errors or {}).get("__name__", ""),
            fields=fields,
            events=events,
            errors=errors or [],
            revision=revision or snapshot.revision,
            secret_names=sorted(snapshot.secrets),
        )

    # "type" is the query parameter of the URL (?type=...)
    # pylint: disable-next=redefined-builtin
    async def new_plugin(request: Request, kind: str, type: str = ""):
        ui.require_login(request)
        snapshot = load(request)
        if snapshot is None:
            return redirect()
        if not _plugin_class(kind, type):
            return ui.render(
                request,
                "plugin_type.html",
                page="config",
                kind=kind,
                kind_label=KINDS[kind][0],
                types=[
                    (name, texts.description(kind, name))
                    for name in KINDS[kind][1].types()
                ],
            )
        return plugin_form(request, snapshot, kind, None, type, "")

    async def edit_plugin(request: Request, kind: str, index: int):
        ui.require_login(request)
        snapshot = load(request)
        if kind not in KINDS or snapshot is None:
            return redirect()
        entries = snapshot.raw[kind]
        if not 0 <= index < len(entries):
            return redirect()
        entry = entries[index]
        if not _plugin_class(kind, entry["type"]):
            ui.flash(
                request,
                f"Unbekannter Typ '{entry['type']}', bitte auf dem Gerät "
                "bearbeiten.",
                ok=False,
            )
            return redirect()
        return plugin_form(
            request,
            snapshot,
            kind,
            index,
            entry["type"],
            entry["name"],
            entry.get("params") or {},
        )

    async def save_plugin(
        request: Request, kind: str, index: Optional[int]
    ) -> Response:
        await ui.check_csrf(request)
        form = await request.form()
        snapshot = load(request)
        if kind not in KINDS or snapshot is None:
            return redirect()
        raw = copy.deepcopy(snapshot.raw)
        entries = raw[kind]
        if index is not None and not 0 <= index < len(entries):
            return redirect()
        old = entries[index] if index is not None else None
        type_name = old["type"] if old else str(form.get("type", ""))
        cls = _plugin_class(kind, type_name)
        if cls is None:
            return redirect()

        fields = forms.build_fields(
            cls.Params.model_json_schema(),
            texts.field_texts(kind, type_name, "params"),
        )
        original = (old.get("params") or {}) if old else {}
        params, field_errors = forms.parse_form(fields, form, original)
        field_errors.update(
            forms.validation_errors(
                cls.Params, params, fields, snapshot.secrets
            )
        )
        name = str(form.get("name", "")).strip()
        others = {
            entry["name"]
            for k in KINDS
            for i, entry in enumerate(raw[k])
            if not (k == kind and i == index)
        }
        if not NAME_PATTERN.match(name):
            field_errors["__name__"] = (
                "Nur Buchstaben, Ziffern, '_' und '-' erlaubt."
            )
        elif name in others:
            field_errors["__name__"] = "Der Name ist schon vergeben."

        def again(errors=None):
            return plugin_form(
                request,
                snapshot,
                kind,
                index,
                type_name,
                name,
                params,
                field_errors,
                errors,
                str(form.get("revision", "")),
            )

        if field_errors:
            return again()

        entry: dict[str, Any] = {"name": name, "type": type_name}
        if params:
            entry["params"] = params
        if old is None:
            entries.append(entry)
        else:
            entries[index] = entry
            if old["name"] != name:
                _rename_references(raw, kind, old["name"], name)

        errors = save(request, raw, str(form.get("revision", "")))
        if errors:
            return again(errors)
        return redirect()

    async def create_plugin(request: Request, kind: str):
        ui.require_login(request)
        return await save_plugin(request, kind, None)

    async def update_plugin(request: Request, kind: str, index: int):
        ui.require_login(request)
        return await save_plugin(request, kind, index)

    async def delete_plugin(request: Request, kind: str, index: int):
        ui.require_login(request)
        await ui.check_csrf(request)
        form = await request.form()
        snapshot = load(request)
        if kind not in KINDS or snapshot is None:
            return redirect()
        raw = copy.deepcopy(snapshot.raw)
        if not 0 <= index < len(raw[kind]):
            return redirect()
        name = raw[kind][index]["name"]
        used = references(raw, kind, name)
        if used:
            ui.flash(
                request,
                f"'{name}' wird noch in Routen verwendet: {', '.join(used)}. "
                "Bitte zuerst die Routen ändern.",
                ok=False,
            )
            return redirect()
        del raw[kind][index]
        errors = save(request, raw, str(form.get("revision", "")))
        if errors:
            ui.flash(request, "; ".join(errors), ok=False)
        return redirect()

    # fixed paths per kind: a path parameter for the kind would also match
    # the paths of the routes ("/config/routes/...")
    def register(kind: str) -> None:
        # "type" is the query parameter of the URL (?type=...)
        # pylint: disable-next=redefined-builtin
        async def get_new(request: Request, type: str = ""):
            return await new_plugin(request, kind, type)

        async def post_new(request: Request):
            return await create_plugin(request, kind)

        async def get_edit(request: Request, index: int):
            return await edit_plugin(request, kind, index)

        async def post_edit(request: Request, index: int):
            return await update_plugin(request, kind, index)

        async def post_delete(request: Request, index: int):
            return await delete_plugin(request, kind, index)

        base = f"/config/{kind}"
        html = {"response_class": HTMLResponse}
        app.add_api_route(f"{base}/new", get_new, methods=["GET"], **html)
        app.add_api_route(f"{base}/new", post_new, methods=["POST"])
        item = f"{base}/{{index}}"
        app.add_api_route(item, get_edit, methods=["GET"], **html)
        app.add_api_route(item, post_edit, methods=["POST"])
        app.add_api_route(
            f"{base}/{{index}}/delete", post_delete, methods=["POST"]
        )

    for kind in KINDS:
        register(kind)

    # --- routes ---

    def route_form(
        request: Request,
        snapshot: Snapshot,
        index: Optional[int],
        route: dict[str, Any],
        actions: list[dict[str, Any]],
        errors: Optional[list[str]] = None,
        revision: Optional[str] = None,
    ) -> HTMLResponse:
        producers = [p["name"] for p in snapshot.raw["producers"]]
        producer = route.get("producer") or (producers[0] if producers else "")
        return ui.render(
            request,
            "route_form.html",
            page="config",
            index=index,
            route=route,
            producer=producer,
            producers=producers,
            events=_events(snapshot.raw, producer),
            consumers=[c["name"] for c in snapshot.raw["consumers"]],
            actions=actions,
            errors=errors or [],
            revision=revision or snapshot.revision,
        )

    @app.get("/config/routes/new", response_class=HTMLResponse)
    async def new_route(request: Request):
        ui.require_login(request)
        snapshot = load(request)
        if snapshot is None:
            return redirect()
        if not snapshot.raw["producers"] or not snapshot.raw["consumers"]:
            ui.flash(
                request,
                "Für eine Route werden mindestens ein Erzeuger und ein "
                "Empfänger benötigt.",
                ok=False,
            )
            return redirect()
        consumer = snapshot.raw["consumers"][0]["name"]
        actions = [_action_block(snapshot.raw, _new_prefix(), consumer)]
        return route_form(request, snapshot, None, {}, actions)

    @app.get("/config/routes/events", response_class=HTMLResponse)
    async def route_events(request: Request, producer: str = ""):
        ui.require_login(request)
        snapshot = load(request)
        events = _events(snapshot.raw, producer) if snapshot else []
        return ui.render(request, "_route_events.html", events=events)

    @app.get("/config/routes/action", response_class=HTMLResponse)
    async def route_action(request: Request, prefix: str = ""):
        ui.require_login(request)
        snapshot = load(request)
        if snapshot is None or not snapshot.raw["consumers"]:
            return HTMLResponse("")
        prefix = prefix if re.match(r"^actions-[0-9a-f]+$", prefix) else ""
        consumer = request.query_params.get(f"{prefix}.consumer") or str(
            snapshot.raw["consumers"][0]["name"]
        )
        block = _action_block(snapshot.raw, prefix or _new_prefix(), consumer)
        return ui.render(
            request,
            "_route_action.html",
            action=block,
            consumers=[c["name"] for c in snapshot.raw["consumers"]],
        )

    @app.get("/config/routes/remove", response_class=HTMLResponse)
    async def route_remove(request: Request):
        ui.require_login(request)
        # htmx replaces the action block with nothing
        return HTMLResponse("")

    @app.get("/config/routes/{index}", response_class=HTMLResponse)
    async def edit_route(request: Request, index: int):
        ui.require_login(request)
        snapshot = load(request)
        if snapshot is None or not 0 <= index < len(snapshot.raw["routes"]):
            return redirect()
        route = snapshot.raw["routes"][index]
        actions = [
            _action_block(
                snapshot.raw,
                _new_prefix(),
                action.get("consumer", ""),
                action.get("params") or {},
            )
            for action in route["actions"]
        ]
        return route_form(request, snapshot, index, route, actions)

    async def save_route(request: Request, index: Optional[int]) -> Response:
        await ui.check_csrf(request)
        form = await request.form()
        snapshot = load(request)
        if snapshot is None:
            return redirect()
        raw = copy.deepcopy(snapshot.raw)
        if index is not None and not 0 <= index < len(raw["routes"]):
            return redirect()

        route: dict[str, Any] = {
            "producer": str(form.get("producer", "")),
            "event": str(form.get("event", "")),
        }
        if form.get("enabled") != "on":
            route["enabled"] = False
        description = str(form.get("description", "")).strip()
        if description:
            route["description"] = description

        # action blocks in the order of the form
        prefixes = []
        for key, _ in form.multi_items():
            match = re.match(r"^(actions-[0-9a-f]+)\.consumer$", key)
            if match and match.group(1) not in prefixes:
                prefixes.append(match.group(1))

        blocks, actions, has_errors = [], [], False
        for prefix in prefixes:
            consumer = str(form.get(f"{prefix}.consumer", ""))
            block = _action_block(raw, prefix, consumer)
            params, field_errors = forms.parse_form(block["fields"], form)
            cls = _consumer_class(raw, consumer)
            if cls is not None:
                field_errors.update(
                    forms.validation_errors(
                        cls.Action, params, block["fields"]
                    )
                )
            has_errors = has_errors or bool(field_errors)
            blocks.append(
                _action_block(raw, prefix, consumer, params, field_errors)
            )
            action: dict[str, Any] = {"consumer": consumer}
            if params:
                action["params"] = params
            actions.append(action)
        route["actions"] = actions

        errors = []
        if not actions:
            errors.append("Mindestens eine Aktion ist erforderlich.")
        if not errors and not has_errors:
            if index is None:
                raw["routes"].append(route)
            else:
                raw["routes"][index] = route
            errors = save(request, raw, str(form.get("revision", "")))
            if not errors:
                return redirect()
        if not errors:
            errors = ["Bitte die markierten Felder korrigieren."]
        return route_form(
            request,
            snapshot,
            index,
            route,
            blocks,
            errors,
            str(form.get("revision", "")),
        )

    @app.post("/config/routes/new")
    async def create_route(request: Request):
        ui.require_login(request)
        return await save_route(request, None)

    @app.post("/config/routes/{index}")
    async def update_route(request: Request, index: int):
        ui.require_login(request)
        return await save_route(request, index)

    async def change_route(
        request: Request, index: int, change: Callable[[list, int], None]
    ) -> Response:
        await ui.check_csrf(request)
        form = await request.form()
        snapshot = load(request)
        if snapshot is None or not 0 <= index < len(snapshot.raw["routes"]):
            return redirect()
        raw = copy.deepcopy(snapshot.raw)
        change(raw["routes"], index)
        errors = save(request, raw, str(form.get("revision", "")))
        if errors:
            ui.flash(request, "; ".join(errors), ok=False)
        return redirect()

    @app.post("/config/routes/{index}/toggle")
    async def toggle_route(request: Request, index: int):
        ui.require_login(request)

        def toggle(routes, i):
            if routes[i].get("enabled", True):
                routes[i]["enabled"] = False
            else:
                routes[i].pop("enabled", None)

        return await change_route(request, index, toggle)

    @app.post("/config/routes/{index}/delete")
    async def delete_route(request: Request, index: int):
        ui.require_login(request)
        return await change_route(
            request, index, lambda routes, i: routes.pop(i)
        )

    # --- secrets ---

    @app.get("/secrets", response_class=HTMLResponse)
    async def secrets_page(request: Request):
        ui.require_login(request)
        snapshot = load(request)
        usage = secret_usage(snapshot.raw) if snapshot else {}
        names = sorted(set(snapshot.secrets) | set(usage)) if snapshot else []
        return ui.render(
            request,
            "secrets.html",
            snapshot=snapshot,
            names=names,
            usage=usage,
            plain=plain_secrets(snapshot.raw) if snapshot else [],
            error="",
        )

    @app.post("/secrets", response_class=HTMLResponse)
    async def set_secret(request: Request):
        ui.require_login(request)
        await ui.check_csrf(request)
        form = await request.form()
        snapshot = load(request)
        if snapshot is None:
            return redirect("/secrets")
        name = str(form.get("name", "")).strip()
        value = str(form.get("value", ""))
        if not SECRET_NAME_PATTERN.match(name):
            ui.flash(
                request,
                "Name: nur Buchstaben, Ziffern und '_' erlaubt.",
                ok=False,
            )
        elif not value:
            ui.flash(request, "Bitte einen Wert eingeben.", ok=False)
        else:
            secrets = {**snapshot.secrets, name: value}
            errors = save(
                request, snapshot.raw, str(form.get("revision", "")), secrets
            )
            if errors:
                ui.flash(request, "; ".join(errors), ok=False)
        return redirect("/secrets")

    @app.post("/secrets/{name}/delete")
    async def delete_secret(request: Request, name: str):
        ui.require_login(request)
        await ui.check_csrf(request)
        form = await request.form()
        snapshot = load(request)
        if snapshot is None:
            return redirect("/secrets")
        used = secret_usage(snapshot.raw).get(name)
        if used:
            ui.flash(
                request,
                f"'{name}' wird noch verwendet: {', '.join(used)}.",
                ok=False,
            )
        elif name in snapshot.secrets:
            secrets = {
                k: v for k, v in snapshot.secrets.items() if k != name
            }
            errors = save(
                request, snapshot.raw, str(form.get("revision", "")), secrets
            )
            if errors:
                ui.flash(request, "; ".join(errors), ok=False)
        return redirect("/secrets")

    # --- YAML: view, edit, upload, download ---

    def yaml_page(
        request: Request,
        text: Optional[str] = None,
        errors: Optional[list[str]] = None,
        checked: bool = False,
        revision: Optional[str] = None,
    ) -> HTMLResponse:
        snapshot = load(request)
        plain = plain_secrets(snapshot.raw) if snapshot else []
        current = (
            store.config_path.read_text(encoding="utf-8")
            if store.config_path.exists()
            else ""
        )
        if plain and snapshot:
            # do not show secrets written directly in the file
            current = dump_masked(snapshot.raw)
        return ui.render(
            request,
            "config_yaml.html",
            page="config",
            text=current if text is None else text,
            editable=snapshot is not None and not plain,
            plain=plain,
            errors=errors or [],
            checked=checked,
            revision=revision or (snapshot.revision if snapshot else ""),
            max_size=MAX_UPLOAD_SIZE,
        )

    async def check_or_save(
        request: Request, text: str, action: str, revision: str
    ) -> Response:
        if action == "save":
            try:
                message = store.save_text(text, revision)
            except ConflictError:
                # keep the old revision: saving again must fail as well
                return yaml_page(
                    request, text, [CONFLICT_MESSAGE], revision=revision
                )
            except ConfigError as e:
                return yaml_page(request, text, e.errors, revision=revision)
            ui.flash(request, message)
            return redirect("/config/yaml")
        try:
            store.check_text(text)
        except ConfigError as e:
            return yaml_page(request, text, e.errors, revision=revision)
        return yaml_page(request, text, checked=True, revision=revision)

    @app.get("/config/yaml", response_class=HTMLResponse)
    async def yaml_view(request: Request):
        ui.require_login(request)
        return yaml_page(request)

    @app.post("/config/yaml", response_class=HTMLResponse)
    async def yaml_edit(request: Request):
        ui.require_login(request)
        await ui.check_csrf(request)
        form = await request.form()
        snapshot = load(request)
        if snapshot is None or plain_secrets(snapshot.raw):
            return redirect("/config/yaml")
        return await check_or_save(
            request,
            str(form.get("text", "")).replace("\r\n", "\n"),
            str(form.get("action", "check")),
            str(form.get("revision", "")),
        )

    @app.post("/config/upload", response_class=HTMLResponse)
    async def yaml_upload(request: Request):
        ui.require_login(request)
        await ui.check_csrf(request)
        form = await request.form()
        upload = form.get("file")
        if not isinstance(upload, StarletteUploadFile):
            return yaml_page(request, errors=["Keine Datei ausgewählt."])
        data = await upload.read(MAX_UPLOAD_SIZE + 1)
        if len(data) > MAX_UPLOAD_SIZE:
            return yaml_page(request, errors=["Die Datei ist zu groß."])
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return yaml_page(
                request, errors=["Die Datei ist keine Textdatei (UTF-8)."]
            )
        return await check_or_save(
            request,
            text.replace("\r\n", "\n"),
            str(form.get("action", "check")),
            str(form.get("revision", "")),
        )

    @app.get("/config/download")
    async def yaml_download(request: Request):
        ui.require_login(request)
        if not store.config_path.exists():
            return redirect("/config/yaml")
        return Response(
            store.config_path.read_bytes(),
            media_type="application/yaml",
            headers={
                "Content-Disposition": 'attachment; filename="config.yaml"'
            },
        )

    # --- backups ---

    @app.get("/config/backups", response_class=HTMLResponse)
    async def backups_page(request: Request):
        ui.require_login(request)
        snapshot = load(request)
        return ui.render(
            request,
            "backups.html",
            page="config",
            backups=store.backups(),
            revision=snapshot.revision if snapshot else "",
        )

    @app.post("/config/backups/{name}/restore")
    async def restore_backup(request: Request, name: str):
        ui.require_login(request)
        await ui.check_csrf(request)
        form = await request.form()
        try:
            message = store.restore(name, str(form.get("revision", "")))
        except ConflictError:
            ui.flash(request, CONFLICT_MESSAGE, ok=False)
        except ConfigError as e:
            ui.flash(
                request,
                "Die Sicherung ist ungültig: " + "; ".join(e.errors),
                ok=False,
            )
        else:
            ui.flash(request, f"Sicherung wiederhergestellt. {message}")
        return redirect("/config/backups")
