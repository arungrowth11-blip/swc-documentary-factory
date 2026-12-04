"""Bounded retry and per-service circuit-breaker primitives."""

import random
import threading
import time


class CircuitOpenError(RuntimeError):
    """Raised when a service circuit is open or a half-open probe is in flight."""


class CircuitBreaker:
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"

    def __init__(self, failure_threshold=5, recovery_timeout=30, clock=time.monotonic):
        if failure_threshold < 1 or recovery_timeout <= 0:
            raise ValueError("Circuit threshold and recovery timeout must be positive")
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self._clock = clock
        self._state = self.CLOSED
        self._failures = 0
        self._opened_at = None
        self._probe_in_flight = False
        self._lock = threading.Lock()

    @property
    def state(self):
        with self._lock:
            if (
                self._state == self.OPEN
                and self._clock() - self._opened_at >= self.recovery_timeout
            ):
                return self.HALF_OPEN
            return self._state

    def before_call(self):
        with self._lock:
            if self._state == self.OPEN:
                if self._clock() - self._opened_at < self.recovery_timeout:
                    raise CircuitOpenError("Service circuit is open; retry after cooldown")
                self._state = self.HALF_OPEN
            if self._state == self.HALF_OPEN:
                if self._probe_in_flight:
                    raise CircuitOpenError("Service circuit is half-open; probe already in flight")
                self._probe_in_flight = True

    def success(self):
        with self._lock:
            self._state = self.CLOSED
            self._failures = 0
            self._opened_at = None
            self._probe_in_flight = False

    def failure(self):
        with self._lock:
            self._probe_in_flight = False
            self._failures += 1
            if self._state == self.HALF_OPEN or self._failures >= self.failure_threshold:
                self._state = self.OPEN
                self._opened_at = self._clock()


def call_with_retry(
    operation,
    breaker,
    is_retryable_result,
    retryable_exceptions,
    max_attempts=5,
    base_delay=1.0,
    max_delay=60.0,
    sleep=time.sleep,
    jitter=random.uniform,
    on_retry=None,
):
    """Call an operation with capped exponential backoff and jitter."""
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least one")
    breaker.before_call()
    for attempt in range(1, max_attempts + 1):
        try:
            result = operation()
        except retryable_exceptions as exc:
            if attempt == max_attempts:
                breaker.failure()
                raise
            delay = min(max_delay, base_delay * (2 ** attempt) + jitter(0, 1))
            if on_retry:
                on_retry(attempt, delay, None, exc)
            sleep(delay)
            continue
        except Exception:
            breaker.success()
            raise

        if is_retryable_result(result):
            if attempt == max_attempts:
                breaker.failure()
                return result
            delay = min(max_delay, base_delay * (2 ** attempt) + jitter(0, 1))
            if on_retry:
                on_retry(attempt, delay, result, None)
            sleep(delay)
            continue

        breaker.success()
        return result

    raise RuntimeError("Retry loop ended without a result")
