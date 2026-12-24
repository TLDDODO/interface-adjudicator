"""HTTP fetch with retry, tiered timeouts and the on-disk cache in front of it.

`agent/literature.py` used a bare `urllib.request.urlopen(url, timeout=25)`: one attempt,
one timeout, and any hiccup - a reset connection, a 429, a slow day at NCBI - propagated as
an exception that the caller turned into a dead end.

`fetch()` instead:
  * serves a cached body when there is one (see `agent/httpcache.py`);
  * retries on the failures that are worth retrying - timeout, connection reset, 5xx, and
    429 - with exponential backoff and a little jitter;
  * honours `Retry-After` on a 429, capped, so a long header cannot stall a run;
  * raises on a 4xx that is not 429, because a bad accession will not fix itself;
  * raises `UpstreamUnavailable` once the attempts are spent, which callers turn into
    `pending` - never a fabricated value, never a crash.

Timeouts are tiered: a later attempt waits longer than the first, so one slow response does
not doom the request while a genuinely dead host still fails quickly.
"""
from __future__ import annotations
import http.client
import os
import random
import socket
import time
import urllib.error
import urllib.request

# attempt 1 gives up quickly, later attempts are more patient
TIMEOUTS = (10.0, 20.0, 30.0)
BACKOFF_BASE = 0.5
BACKOFF_MAX = 8.0
RETRY_AFTER_MAX = 10.0          # a 429 asking for longer than this is backed off instead

RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504, 408})
RETRYABLE_ERRORS = (socket.timeout, TimeoutError, ConnectionResetError, ConnectionAbortedError,
                    http.client.IncompleteRead, http.client.RemoteDisconnected)


class UpstreamUnavailable(Exception):
    """Every attempt failed. Callers report `pending`; they must not substitute a value."""

    def __init__(self, source: str, url: str, attempts: int, last_error: str,
                 status: int | None = None):
        self.source, self.url, self.attempts = source, url, attempts
        self.last_error, self.status = last_error, status
        super().__init__(f"{source} unavailable after {attempts} attempt(s): {last_error}")

    def as_pending(self, note: str | None = None) -> dict:
        out = {"status": "pending", "real": False, "source": self.source,
               "attempts": self.attempts, "error": self.last_error,
               "note": note or (f"{self.source} could not be reached after {self.attempts} "
                                f"attempts; no value is substituted")}
        if self.status is not None:
            out["http_status"] = self.status
        return out


def backoff_delay(attempt: int) -> float:
    """Seconds to wait before attempt `attempt` (1-based), without jitter."""
    return min(BACKOFF_BASE * (2 ** max(attempt - 1, 0)), BACKOFF_MAX)


def _retry_after(exc) -> float | None:
    try:
        raw = exc.headers.get("Retry-After")
    except Exception:
        return None
    if not raw:
        return None
    try:
        return max(0.0, min(float(raw), RETRY_AFTER_MAX))
    except (TypeError, ValueError):
        return None


def default_attempts(fallback: int) -> int:
    """$HTTP_RETRIES caps the attempt count; the offline test suite sets it to 1 so a
    blocked socket fails immediately instead of sleeping through the backoff."""
    raw = os.environ.get("HTTP_RETRIES")
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    return fallback


def timeouts() -> tuple[float, ...]:
    override = os.environ.get("HTTP_TIMEOUTS")
    if override:
        try:
            vals = tuple(float(x) for x in override.split(",") if x.strip())
            if vals:
                return vals
        except ValueError:
            pass
    return TIMEOUTS


def fetch(url: str, *, source: str, ttl: float | None = None, attempts: int | None = None,
          use_cache: bool = True, opener=None, sleep=time.sleep, jitter: bool = True) -> bytes:
    """Response body as bytes. Raises UpstreamUnavailable when the attempts are spent, or
    the underlying HTTPError for a non-retryable 4xx."""
    from . import httpcache

    if use_cache:
        hit = httpcache.get(url, source=source)
        if hit is not None:
            return hit

    opener = opener or urllib.request.urlopen
    tiers = timeouts()
    n = attempts or default_attempts(len(tiers))
    last_error = "no attempt was made"
    last_status: int | None = None
    wait: float | None = None            # set by a 429's Retry-After, used before the next try

    for attempt in range(1, n + 1):
        if attempt > 1:
            if wait is None:
                wait = backoff_delay(attempt - 1)
                if jitter:
                    wait += random.uniform(0, wait * 0.1)
            sleep(wait)
            wait = None
        try:
            with opener(url, timeout=tiers[min(attempt - 1, len(tiers) - 1)]) as resp:
                data = resp.read()
            if use_cache:
                httpcache.put(url, data, source=source, ttl=ttl)
            return data
        except urllib.error.HTTPError as exc:
            last_status, last_error = exc.code, f"HTTP {exc.code}"
            if exc.code not in RETRYABLE_STATUS:
                raise                       # 404 on a bad accession will not fix itself
            wait = _retry_after(exc)        # None -> plain exponential backoff
        except RETRYABLE_ERRORS as exc:
            last_error = f"{type(exc).__name__}: {exc}"[:200]
        except urllib.error.URLError as exc:
            last_error = f"URLError: {exc.reason}"[:200]
        except OSError as exc:
            last_error = f"{type(exc).__name__}: {exc}"[:200]

    raise UpstreamUnavailable(source, url, n, last_error, last_status)
