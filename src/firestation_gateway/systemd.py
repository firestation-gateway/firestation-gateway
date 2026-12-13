"""Notifications to systemd (sd_notify), without additional dependencies.

Used with 'Type=notify' and 'WatchdogSec=' in the service unit:
  - READY=1: the gateway is started (systemd waits for it on start)
  - WATCHDOG=1: the gateway is healthy; systemd restarts the service if
    it is not sent within WatchdogSec
  - STOPPING=1: the gateway is stopping

Without systemd (no NOTIFY_SOCKET in the environment) nothing is sent.
"""

import logging
import os
import socket

LOGGER = logging.getLogger(__name__)


def notify(state: str) -> bool:
    """Send a state to systemd. Returns True if sent."""
    address = os.environ.get("NOTIFY_SOCKET")
    if not address:
        return False
    if address.startswith("@"):
        # abstract socket address
        address = "\0" + address[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.connect(address)
            sock.sendall(state.encode())
    except OSError as e:
        LOGGER.warning("systemd notify '%s' failed: %s", state, e)
        return False
    return True
