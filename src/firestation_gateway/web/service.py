"""Start, stop and restart the gateway service (systemd).

The web front-end runs as an unprivileged user. The installer adds a
polkit rule which allows this user exactly these three verbs for the
gateway unit, so no sudo is needed.
"""

import dataclasses
import subprocess

VERBS = ("start", "stop", "restart")
TIMEOUT = 15

# ActiveState values of systemd
STOPPED = ("inactive", "failed")
BUSY = ("activating", "deactivating", "reloading")

_DONE = {
    "start": "Das Gateway wird gestartet.",
    "stop": "Das Gateway wird gestoppt. Alarme werden nicht mehr "
    "weitergeleitet.",
    "restart": "Das Gateway wird neu gestartet.",
}
_FAILED = {
    "start": "Starten fehlgeschlagen",
    "stop": "Stoppen fehlgeschlagen",
    "restart": "Neustart fehlgeschlagen",
}


@dataclasses.dataclass(frozen=True)
class ServiceState:
    """State of the gateway unit as systemd reports it."""

    # systemd knows the unit (False: no systemd, unit not installed)
    known: bool
    # ActiveState, e.g. "active", "inactive", "failed", "activating"
    active: str = ""

    @property
    def running(self) -> bool:
        return self.known and self.active == "active"

    @property
    def stopped(self) -> bool:
        return self.known and self.active in STOPPED

    @property
    def busy(self) -> bool:
        return self.known and self.active in BUSY


UNKNOWN = ServiceState(known=False)


class ServiceControl:
    """Control the gateway unit with systemctl."""

    def __init__(self, service: str):
        self.service = service

    def _systemctl(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["systemctl", "--no-ask-password", *args],
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            check=False,
        )

    def state(self) -> ServiceState:
        """Current state of the unit; UNKNOWN without systemd."""
        try:
            result = self._systemctl(
                "show", "--property", "LoadState,ActiveState", self.service
            )
        except (OSError, subprocess.TimeoutExpired):
            return UNKNOWN
        if result.returncode != 0:
            return UNKNOWN
        values = dict(
            line.split("=", 1)
            for line in result.stdout.splitlines()
            if "=" in line
        )
        if values.get("LoadState") != "loaded":
            return UNKNOWN
        return ServiceState(known=True, active=values.get("ActiveState", ""))

    def control(self, verb: str) -> tuple[bool, str]:
        """Start, stop or restart the unit.

        Does not wait until the job is done (--no-block), the status page
        shows the progress. Returns (ok, message for the user).
        """
        if verb not in VERBS:
            raise ValueError(f"unknown verb: {verb}")
        try:
            result = self._systemctl("--no-block", verb, self.service)
        except (OSError, subprocess.TimeoutExpired) as e:
            return False, f"{_FAILED[verb]}: {e}"
        if result.returncode == 0:
            return True, _DONE[verb]
        error = result.stderr.strip() or f"Exit-Code {result.returncode}"
        if "authentication" in error.lower() or "access denied" in error.lower():
            error = (
                "Keine Berechtigung. Die polkit-Regel fehlt, bitte das "
                "Installationsskript erneut ausführen."
            )
        return False, f"{_FAILED[verb]}: {error}"
