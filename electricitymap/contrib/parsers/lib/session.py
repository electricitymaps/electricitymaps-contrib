"""Shared transport-layer helpers for parser HTTP sessions."""

import threading
import time
from datetime import timedelta

from requests import Session
from requests.adapters import HTTPAdapter
from urllib3 import BaseHTTPResponse
from urllib3.exceptions import MaxRetryError
from urllib3.util.retry import Retry

# 3 retries on 429 + transient 5xx, 0/2/4 s exponential backoff. urllib3
# honours `Retry-After` for free. Pass a custom `Retry` to `mount_retry`
# to widen `allowed_methods` (e.g. POST for OAuth token endpoints).
#
# Does NOT reliably cover `ConnectTimeoutError` — #8616 tried `connect=N`,
# #8617 reverted it. Parsers needing that add an app-level loop on top
# (see ESIOS.fetch_exchange).
DEFAULT_RETRY = Retry(
    total=3,
    backoff_factor=2,
    status_forcelist=[429, 500, 502, 503, 504],
    allowed_methods=["GET"],
)


def mount_retry(session: Session, retry: Retry = DEFAULT_RETRY) -> Session:
    """Mount a retrying HTTPAdapter on `session` for http(s)://.

    Idempotent — re-mounting overrides the previous adapter with one
    carrying the same Retry config, so calling this multiple times is
    safe (each public fetcher can call it without coordinating).
    Returns `session` so the call composes with `session or Session()`.
    """
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


class RateLimiter:
    """Space out requests to a source, across all the threads of the process."""

    def __init__(self, min_interval: timedelta):
        self._min_interval = min_interval.total_seconds()
        self._lock = threading.Lock()
        self._next_slot = 0.0

    def wait(self) -> None:
        """Block until the caller may send its request."""
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next_slot)
            self._next_slot = slot + self._min_interval
        time.sleep(slot - now)


class RateLimitedRetry(Retry):
    """A `Retry` whose retries also go through a `RateLimiter`.

    A `Retry-After` longer than `max_retry_after` ends the retries.
    """

    def __init__(
        self,
        rate_limiter: RateLimiter,
        max_retry_after: timedelta,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self._rate_limiter = rate_limiter
        self._max_retry_after = max_retry_after

    def new(self, **kwargs) -> "RateLimitedRetry":
        # urllib3 builds a new instance for each attempt.
        return super().new(
            rate_limiter=self._rate_limiter,
            max_retry_after=self._max_retry_after,
            **kwargs,
        )

    def increment(
        self, method=None, url=None, response=None, error=None, _pool=None, **kwargs
    ) -> "RateLimitedRetry":
        retry_after = self.get_retry_after(response) if response else None
        if (
            retry_after is not None
            and retry_after > self._max_retry_after.total_seconds()
        ):
            # urllib3 returns the response if `raise_on_status` is False.
            raise MaxRetryError(_pool, url, error)
        return super().increment(method, url, response, error, _pool, **kwargs)

    def sleep(self, response: BaseHTTPResponse | None = None) -> None:
        super().sleep(response)
        self._rate_limiter.wait()
