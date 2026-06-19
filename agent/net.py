"""Resilience helpers: bounded retries with exponential backoff for transient
failures. Used to wrap IDEMPOTENT reads only (market data, balance queries).

NEVER wrap a swap in this — retrying a swap risks double execution. Writes get one
attempt and a clean failure.
"""
from __future__ import annotations

import time
from typing import Callable, TypeVar

from .obs import log

T = TypeVar("T")


class TransientError(Exception):
    """A failure worth retrying (timeout, 5xx, connection reset)."""


def with_retries(
    fn: Callable[[], T],
    *,
    attempts: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 15.0,
    label: str = "call",
) -> T:
    """Run `fn`, retrying transient failures with exponential backoff.

    Raises the last exception if all attempts fail.
    """
    last: Exception | None = None
    for i in range(attempts):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001 — caller decides what's retryable via fn
            last = e
            if i == attempts - 1:
                log().error("%s failed after %d attempts: %s", label, attempts, e)
                raise
            delay = min(max_delay, base_delay * (2 ** i))
            log().warning("%s failed (attempt %d/%d): %s — retrying in %.1fs",
                          label, i + 1, attempts, e, delay)
            time.sleep(delay)
    assert last is not None
    raise last
