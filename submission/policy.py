"""Reliability policy for the streaming LLM gateway."""

from __future__ import annotations

import random
import threading
import time

CONFIG = {
    "primary_model": "main-large",
    "fallback_model": "fallback-small",
    "max_attempts": 2,
    "request_timeout_s": 10.0,
    "max_inflight": 12,
    "tenant_rate_per_s": 9.5,
    "tenant_burst": 12,
    "breaker_failure_threshold": 5,
    "breaker_reset_s": 2.0,
}

BACKOFF_BASE_S = 0.05
BACKOFF_CAP_S = 0.2


def backoff_delay(attempt: int, retry_after_s: float | None, rng: random.Random) -> float:
    """Use full jitter; a provider-supplied delay is a minimum."""
    exponent = min(2, max(0, attempt - 1))
    ceiling = min(BACKOFF_CAP_S, BACKOFF_BASE_S * 2**exponent)
    return max(retry_after_s or 0.0, rng.uniform(0.0, ceiling))


def is_retryable(status: int) -> bool:
    """Retry transient server failures. The same key shares quota across models."""
    return status in (500, 502, 503, 504)


class CircuitBreaker:
    """Open after consecutive failures and admit one probe after cooldown."""

    def __init__(self, failure_threshold: int, reset_s: float):
        self.failure_threshold = failure_threshold
        self.reset_s = reset_s
        self.state = "closed"
        self._lock = threading.Lock()
        self._failures = 0
        self._probe_at = 0.0
        self._generation = 0
        # The gateway calls allow() and records the attempt on the same thread.
        self._admission = threading.local()

    def allow(self) -> bool:
        with self._lock:
            if self.state == "half-open":
                return False
            if self.state == "open":
                if now() < self._probe_at:
                    return False
                self.state = "half-open"
            self._admission.generation = self._generation
            return True

    def record(self, success: bool) -> None:
        with self._lock:
            admitted = getattr(self._admission, "generation", self._generation)
            if self.state == "open" or admitted != self._generation:
                return
            if success:
                self.state = "closed"
                self._failures = 0
            elif self.state == "half-open" or self._failures + 1 >= self.failure_threshold:
                self.state = "open"
                self._probe_at = now() + self.reset_s
                self._generation += 1
            else:
                self._failures += 1


class TokenBucket:
    """Limit each tenant with an independently refilled request bucket."""

    def __init__(self, rate_per_s: float, burst: int):
        self.rate_per_s = rate_per_s
        self.burst = burst
        self.lock = threading.Lock()
        self._tokens = float(burst)
        self._updated_at = now()

    def allow(self) -> bool:
        with self.lock:
            current = now()
            elapsed = current - self._updated_at
            self._tokens = min(self.burst, self._tokens + elapsed * self.rate_per_s)
            self._updated_at = current
            if self._tokens < 1.0:
                return False
            self._tokens -= 1.0
            return True


def should_shed(inflight: int, recent_p95_ttft_ms: float | None) -> bool:
    """Bound queue pressure using the gateway's current in-flight count."""
    return inflight >= CONFIG["max_inflight"]


def now() -> float:
    return time.monotonic()
