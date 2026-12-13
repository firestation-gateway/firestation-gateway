"""Runtime of the gateway: creates, starts and stops all plugins."""

import logging
import threading
import time

from . import systemd
from .config import GatewayConfig
from .plugin import Consumer, Producer
from .router import Router

LOGGER = logging.getLogger(__name__)

# max. time in s to wait for the plugins on stop, e.g. for consumers
# sending queued alarms
STOP_TIMEOUT = 30.0
# interval of the main loop in s
LOOP_INTERVAL = 1.0


class Gateway:
    """All plugins of a configuration and the router between them."""

    def __init__(self, cfg: GatewayConfig) -> None:
        self.consumers: list[Consumer] = [
            spec.create() for spec in cfg.consumers
        ]
        self.router = Router(cfg.routes, {c.name: c for c in self.consumers})
        self.producers: list[Producer] = [
            spec.create(publish=self.router.publish) for spec in cfg.producers
        ]
        self._stop_event = threading.Event()

    def start(self) -> None:
        """Start all plugin threads."""
        # consumers first, so they are ready for the first events
        for consumer in self.consumers:
            consumer.start()
        for producer in self.producers:
            producer.start()

    def stop(self, timeout: float = STOP_TIMEOUT) -> None:
        """Stop all plugin threads.

        Producers are stopped first, so no new events are created. Then
        the consumers handle all queued events (e.g. an alarm right before
        the stop) and stop.
        """
        deadline = time.monotonic() + timeout

        def join(plugins):
            for plugin in plugins:
                plugin.join(max(0.0, deadline - time.monotonic()))
                if plugin.is_alive():
                    LOGGER.warning(
                        "%s: not stopped within %ss", plugin.name, timeout
                    )

        for producer in self.producers:
            producer.stop()
        # wait for the producers before stopping the consumers, otherwise
        # an event could be queued after the stop marker and get lost
        join(self.producers)
        for consumer in self.consumers:
            consumer.stop()
        join(self.consumers)

    def request_stop(self) -> None:
        """Request run() to stop. Can be called from any thread."""
        self._stop_event.set()

    def check_health(self) -> list[str]:
        """Return the problems of all plugins (empty if all are healthy)."""
        problems = []
        for plugin in [*self.producers, *self.consumers]:
            problem = plugin.health()
            if problem is not None:
                problems.append(f"{plugin.name}: {problem}")
        return problems

    def run(self) -> bool:
        """Start the plugins and run until request_stop() is called.

        Stops early if a plugin is unhealthy (e.g. its thread died), so the
        service can be restarted. Returns False in this case.
        """
        self.start()
        systemd.notify("READY=1")
        healthy = True
        try:
            while not self._stop_event.wait(LOOP_INTERVAL):
                problems = self.check_health()
                if problems:
                    for problem in problems:
                        LOGGER.error("Unhealthy: %s", problem)
                    healthy = False
                    break
                # only a healthy gateway resets the systemd watchdog
                systemd.notify("WATCHDOG=1")
        finally:
            LOGGER.info("Stopping...")
            systemd.notify("STOPPING=1")
            self.stop()
        return healthy
