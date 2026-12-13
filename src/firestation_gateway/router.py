"""Routing of producer events to consumer actions.

A route connects an event of a producer (e.g. "alarm" of "RWM") with one
or more actions. An action is executed by a consumer with the parameters
of the action (e.g. destination and text of an SDS).
"""

import dataclasses
import logging
from collections import defaultdict

from .plugin import ActionParams, Consumer, Event

LOGGER = logging.getLogger(__name__)


@dataclasses.dataclass(frozen=True)
class RouteAction:
    """Action of a route, executed by a consumer."""

    consumer: str
    params: ActionParams


@dataclasses.dataclass(frozen=True)
class Route:
    """Connects an event of a producer with actions."""

    producer: str
    event: str
    actions: tuple[RouteAction, ...]
    enabled: bool = True
    description: str = ""


class Router:
    """Passes the events of all producers to the consumers of the routes.

    publish() is called in the threads of the producers. It only puts the
    events into the queues of the consumers, so it does not block.
    """

    def __init__(
        self, routes: list[Route], consumers: dict[str, Consumer]
    ) -> None:
        self._consumers = consumers
        self._routes: dict[tuple[str, str], list[Route]] = defaultdict(list)
        for route in routes:
            for action in route.actions:
                if action.consumer not in consumers:
                    raise ValueError(f"Unknown consumer '{action.consumer}'")
            self._routes[(route.producer, route.event)].append(route)

    def publish(self, event: Event) -> None:
        """Submit an event to the consumers of all matching routes."""
        routes = self._routes.get((event.producer, event.event), [])
        if not routes:
            LOGGER.debug("No route for event '%s'", event.name)
        for route in routes:
            if not route.enabled:
                if route.description:
                    LOGGER.info(
                        "Route '%s' for '%s' disabled",
                        route.description,
                        event.name,
                    )
                else:
                    LOGGER.info("Route for '%s' disabled", event.name)
                continue
            for action in route.actions:
                self._consumers[action.consumer].submit(event, action.params)
