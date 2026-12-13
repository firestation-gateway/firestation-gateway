"""Producer emitting events at fixed times, e.g. a weekly test alarm."""

import datetime
import logging
import time
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field

from firestation_gateway.plugin import PluginParams, Producer

LOGGER = logging.getLogger(__name__)

# interval of checking the time (s)
CHECK_INTERVAL = 1.0
# exists while systemd-timesyncd has synchronized the clock
TIMESYNC_DIR = Path("/run/systemd/timesync")

# German abbreviations, as used in the configuration
WEEKDAYS = ("mo", "di", "mi", "do", "fr", "sa", "so")

TimeOfDay = Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]
Weekday = Literal["mo", "di", "mi", "do", "fr", "sa", "so"]


class Schedule(Producer):
    """Emits 'trigger' at the given times of day.

    Each time is triggered at most once per day, also if the gateway
    reloads within that minute. A time missed (e.g. during a restart) is
    not caught up.
    """

    type = "schedule"
    events = ("trigger",)

    class Params(PluginParams):
        at: list[TimeOfDay] = Field(
            min_length=1, description="Times of day (HH:MM)"
        )
        weekdays: list[Weekday] = Field(
            default=list(WEEKDAYS),
            min_length=1,
            description="Weekdays (mo, di, mi, do, fr, sa, so)",
        )

    def setup(self) -> None:
        self.params: Schedule.Params
        self._times = set(self.params.at)
        self._weekdays = {WEEKDAYS.index(day) for day in self.params.weekdays}
        # the current minute counts as triggered: a reload within the
        # minute of a time must not trigger it a second time
        now = self._now()
        self._triggered = {(now.date(), now.strftime("%H:%M"))}
        LOGGER.info(
            "%s: at %s on %s",
            self.name,
            ", ".join(sorted(self._times)),
            ", ".join(self.params.weekdays),
        )
        if TIMESYNC_DIR.is_dir() and not (
            TIMESYNC_DIR / "synchronized"
        ).exists():
            LOGGER.warning(
                "%s: system clock is not synchronized, times may be wrong",
                self.name,
            )

    @staticmethod
    def _now() -> datetime.datetime:
        return datetime.datetime.now()

    def check(self, now: datetime.datetime) -> bool:
        """Emit 'trigger' if a time is due. Returns True if emitted."""
        minute = now.strftime("%H:%M")
        key = (now.date(), minute)
        if (
            minute not in self._times
            or now.weekday() not in self._weekdays
            or key in self._triggered
        ):
            return False
        # keep only today's entries
        self._triggered = {k for k in self._triggered if k[0] == key[0]}
        self._triggered.add(key)
        LOGGER.info("%s: %s", self.name, minute)
        self.emit("trigger", time=minute)
        return True

    def run(self) -> None:
        while self.running:
            self.heartbeat()
            self.check(self._now())
            time.sleep(CHECK_INTERVAL)
