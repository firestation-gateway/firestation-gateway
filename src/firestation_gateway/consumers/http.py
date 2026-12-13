"""Helpers for consumers using HTTP (requests)."""

import functools
from typing import Callable, TypeVar

import requests

from firestation_gateway.plugin import RetryableError

T = TypeVar("T")


def temporary_errors(func: Callable[..., T]) -> Callable[..., T]:
    """Wrap func to raise RetryableError on temporary HTTP errors.

    Temporary: connection errors, timeouts and the HTTP status codes 429
    and 5xx. Other errors (e.g. 400, 401) are raised unchanged, retrying
    would not help.

    Usage: self.retry(temporary_errors(client.send), data)
    """

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except (requests.ConnectionError, requests.Timeout) as e:
            raise RetryableError(str(e)) from e
        except requests.HTTPError as e:
            status = e.response.status_code if e.response is not None else 0
            if status == 429 or status >= 500:
                raise RetryableError(str(e)) from e
            raise

    return wrapper
