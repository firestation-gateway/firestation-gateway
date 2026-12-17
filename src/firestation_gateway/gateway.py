"""Runtime of the gateway: creates, starts and stops all plugins.

Gateway: the plugins of one configuration and the router between them.
Runner: runs a Gateway, checks its health, reloads the configuration on
request and reports the status (status file, systemd).
"""

import logging
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from . import systemd
from .config import ConfigError, GatewayConfig
from .plugin import Consumer, Event, Producer
from .router import Router
from .status import Status

LOGGER = logging.getLogger(__name__)

# max. time in s to wait for the plugins on stop, e.g. for consumers
# sending queued alarms
STOP_TIMEOUT = 30.0
# interval of the main loop in s
LOOP_INTERVAL = 1.0


class Gateway:
    """All plugins of a configuration and the router between them."""

    def __init__(
        self, cfg: GatewayConfig, status: Optional[Status] = None
    ) -> None:
        self.status = status or Status(None)
        self.consumers: list[Consumer] = []
        self.producers: list[Producer] = []
        try:
            for spec in cfg.consumers:
                self.consumers.append(
                    spec.create(report=self.status.delivery)
                )
            self.router = Router(
                cfg.routes, {c.name: c for c in self.consumers}
            )
            for spec in cfg.producers:
                self.producers.append(spec.create(publish=self._publish))
        except BaseException:
            # release what is already open (e.g. GPIO lines), so the old
            # configuration can be started again
            self._close()
            raise

    def _publish(self, event: Event) -> None:
        self.status.event(event)
        self.router.publish(event)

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
        self._close()

    def _close(self) -> None:
        """Release the resources of all plugins (e.g. GPIO lines)."""
        for plugin in [*self.producers, *self.consumers]:
            try:
                plugin.close()
            except Exception:  # pylint: disable=broad-exception-caught
                LOGGER.exception("%s: error on close", plugin.name)

    def check_health(self) -> list[str]:
        """Return the problems of all plugins (empty if all are healthy)."""
        problems = []
        for plugin in [*self.producers, *self.consumers]:
            problem = plugin.health()
            if problem is not None:
                problems.append(f"{plugin.name}: {problem}")
        return problems


class Runner:
    """Runs the gateway until stopped, reloads the configuration on request.

    request_stop() and request_reload() can be called from any thread or a
    signal handler.
    """

    def __init__(
        self,
        cfg: GatewayConfig,
        load: Callable[[], GatewayConfig],
        config_path: Path,
        status: Optional[Status] = None,
    ) -> None:
        self.cfg = cfg
        self._load = load
        self._config_path = config_path
        self.status = status or Status(None)
        self.gateway: Optional[Gateway] = None
        self._stop = threading.Event()
        self._reload = threading.Event()
        self._wake = threading.Event()

    def request_stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def request_reload(self) -> None:
        self._reload.set()
        self._wake.set()

    def _start(self, cfg: GatewayConfig) -> Gateway:
        gateway = Gateway(cfg, self.status)
        gateway.start()
        self.status.set_config(self._config_path, cfg.version, gateway)
        self.status.set_state("running")
        self.status.write(time.monotonic())
        return gateway

    def _do_reload(self) -> None:
        """Load the configuration again and restart the plugins with it.

        An invalid configuration is not used, the gateway keeps running
        with the current one.
        """
        LOGGER.info("Reloading configuration...")
        try:
            cfg = self._load()
        except ConfigError as e:
            LOGGER.error("Reload: invalid configuration, not used:")
            for error in e.errors:
                LOGGER.error("  %s", error)
            self.status.set_reload(False, e.errors)
            return
        for warning in cfg.warnings:
            LOGGER.warning(warning)

        assert self.gateway is not None
        self.status.set_state("reloading")
        self.status.write(time.monotonic())
        # the old plugins must be stopped first, e.g. a GPIO line cannot
        # be opened twice
        self.gateway.stop()
        self.gateway = None
        try:
            self.gateway = self._start(cfg)
        except Exception as e:  # pylint: disable=broad-exception-caught
            LOGGER.exception("Reload: start failed, using old configuration")
            self.gateway = self._start(self.cfg)
            # report only now: the plugins run again (with the old config)
            self.status.set_reload(False, [f"Start failed: {e}"])
            return
        self.cfg = cfg
        self.status.set_reload(True)
        LOGGER.info("Configuration reloaded")

    def run(self) -> bool:
        """Run until request_stop() is called.

        Stops early if a plugin is unhealthy (e.g. its thread died), so the
        service can be restarted. Returns False in this case.
        """
        self.gateway = self._start(self.cfg)
        systemd.notify("READY=1")
        healthy = True
        try:
            while True:
                self._wake.wait(LOOP_INTERVAL)
                self._wake.clear()
                if self._stop.is_set():
                    break
                if self._reload.is_set():
                    self._reload.clear()
                    self._do_reload()

                problems = self.gateway.check_health()
                self.status.set_health(problems)
                if problems:
                    for problem in problems:
                        LOGGER.error("Unhealthy: %s", problem)
                    healthy = False
                    break
                # only a healthy gateway resets the systemd watchdog
                systemd.notify("WATCHDOG=1")
                self.status.write_if_needed(time.monotonic())
        finally:
            LOGGER.info("Stopping...")
            systemd.notify("STOPPING=1")
            self.status.set_state("stopping")
            self.status.write(time.monotonic())
            if self.gateway is not None:
                self.gateway.stop()
            self.status.set_state("stopped")
            self.status.write(time.monotonic())
        return healthy
