"""Status of the running gateway, written to a JSON file.

The status file is read by the web front-end (a separate process). It
contains the health of the plugins, the last events and the results of
the last deliveries of the consumers. It is written atomically by the
main loop, so a reader never sees a partially written file.

With systemd ('RuntimeDirectory=firestation-gateway') the file is located
in /run/firestation-gateway (RAM), so frequent writes do not wear out an
SD card.
"""

import collections
import datetime
import json
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Optional

import firestation_gateway

from .plugin import Event

LOGGER = logging.getLogger(__name__)

STATUS_FILE = "status.json"
# number of recent events and deliveries in the status
HISTORY_SIZE = 20
# the file is rewritten at least this often (s), even without changes,
# so a reader can detect a gateway which does not run any more
MAX_AGE = 10.0


def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def default_path(config_path: Path) -> Path:
    """Default path: systemd runtime directory or next to the config."""
    runtime_dir = os.environ.get("RUNTIME_DIRECTORY")
    if runtime_dir:
        # systemd may pass several directories separated by ':'
        return Path(runtime_dir.split(":")[0]) / STATUS_FILE
    return config_path.parent / STATUS_FILE


class Status:
    """Thread safe collection of the gateway status.

    The producer and consumer threads record events and deliveries, the
    main loop writes the file with write_if_needed().
    """

    def __init__(self, path: Optional[Path]) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._dirty = True
        self._written = 0.0
        self._data: dict[str, Any] = {
            "version": firestation_gateway.__version__,
            "pid": os.getpid(),
            "started": _now(),
            "updated": None,
            "state": "starting",
            "config": None,
            "reload": None,
            "healthy": True,
            "problems": [],
            "producers": [],
            "consumers": [],
            "events": collections.deque(maxlen=HISTORY_SIZE),
            "deliveries": collections.deque(maxlen=HISTORY_SIZE),
            "last_delivery": {},
        }

    def _update(self, **values: Any) -> None:
        with self._lock:
            self._data.update(values)
            self._dirty = True

    def set_state(self, state: str) -> None:
        """Set the state: starting, running, reloading, stopping, stopped."""
        self._update(state=state)

    def set_config(self, path: Path, version: int, gateway: Any) -> None:
        """Set the loaded configuration and its plugins."""
        self._update(
            config={"path": str(path), "version": version, "loaded": _now()},
            producers=[
                {"name": p.name, "type": p.type} for p in gateway.producers
            ],
            consumers=[
                {
                    "name": c.name,
                    "type": c.type,
                    "testmode": bool(getattr(c.params, "testmode", False)),
                }
                for c in gateway.consumers
            ],
        )

    def set_reload(self, ok: bool, errors: Optional[list[str]] = None) -> None:
        """Set the result of the last reload."""
        self._update(reload={"time": _now(), "ok": ok, "errors": errors or []})

    def set_health(self, problems: list[str]) -> None:
        with self._lock:
            if problems != self._data["problems"]:
                self._data["problems"] = problems
                self._data["healthy"] = not problems
                self._dirty = True

    def event(self, event: Event) -> None:
        """Record an event of a producer."""
        with self._lock:
            self._data["events"].appendleft(
                {
                    "time": _now(),
                    "producer": event.producer,
                    "event": event.event,
                }
            )
            self._dirty = True

    def delivery(
        self, consumer: str, event: Event, ok: bool, message: str = ""
    ) -> None:
        """Record the result of an action of a consumer."""
        entry = {
            "time": _now(),
            "consumer": consumer,
            "event": event.name,
            "ok": ok,
            "message": message,
        }
        with self._lock:
            self._data["deliveries"].appendleft(entry)
            self._data["last_delivery"][consumer] = entry
            self._dirty = True

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            data = dict(self._data)
            data["events"] = list(data["events"])
            data["deliveries"] = list(data["deliveries"])
            data["last_delivery"] = dict(data["last_delivery"])
            return data

    def write_if_needed(self, now: float) -> None:
        """Write the file if changed or older than MAX_AGE."""
        if self._dirty or now - self._written >= MAX_AGE:
            self.write(now)

    def write(self, now: float = 0.0) -> None:
        """Write the status file atomically. Errors are only logged."""
        if self.path is None:
            return
        with self._lock:
            self._data["updated"] = _now()
            self._dirty = False
        self._written = now
        data = self.snapshot()
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(
                dir=self.path.parent, prefix=f".{self.path.name}."
            )
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            os.chmod(tmp, 0o644)
            os.replace(tmp, self.path)
        except OSError as e:
            LOGGER.warning("Status file '%s' not written: %s", self.path, e)
            if tmp is not None and os.path.exists(tmp):
                os.unlink(tmp)
