import unittest

from factory.resilience import CircuitBreaker, CircuitOpenError, call_with_retry


class ResilienceTests(unittest.TestCase):
    def test_breaker_opens_after_five_failures_and_allows_one_probe(self):
        now = [0.0]
        breaker = CircuitBreaker(recovery_timeout=10, clock=lambda: now[0])
        for _ in range(4):
            breaker.before_call()
            breaker.failure()
        self.assertEqual(breaker.state, CircuitBreaker.CLOSED)
        breaker.before_call()
        breaker.failure()
        self.assertEqual(breaker.state, CircuitBreaker.OPEN)
        with self.assertRaises(CircuitOpenError):
            breaker.before_call()

        now[0] = 10.0
        breaker.before_call()
        self.assertEqual(breaker.state, CircuitBreaker.HALF_OPEN)
        with self.assertRaises(CircuitOpenError):
            breaker.before_call()
        breaker.success()
        self.assertEqual(breaker.state, CircuitBreaker.CLOSED)

    def test_retry_uses_exponential_backoff_with_jitter(self):
        attempts = []
        delays = []
        outcomes = iter(("retry", "retry", "success"))
        result = call_with_retry(
            lambda: (attempts.append(1), next(outcomes))[1],
            CircuitBreaker(),
            lambda value: value == "retry",
            (OSError,),
            sleep=delays.append,
            jitter=lambda _low, _high: 0.25,
        )
        self.assertEqual(result, "success")
        self.assertEqual(len(attempts), 3)
        self.assertEqual(delays, [2.25, 4.25])

    def test_retry_exhaustion_counts_as_one_circuit_failure(self):
        breaker = CircuitBreaker(failure_threshold=1)
        with self.assertRaises(OSError):
            call_with_retry(
                lambda: (_ for _ in ()).throw(OSError("network unavailable")),
                breaker,
                lambda _value: False,
                (OSError,),
                max_attempts=2,
                sleep=lambda _delay: None,
                jitter=lambda _low, _high: 0,
            )
        self.assertEqual(breaker.state, CircuitBreaker.OPEN)

    def test_half_open_probe_failure_reopens_circuit(self):
        now = [0.0]
        breaker = CircuitBreaker(failure_threshold=1, recovery_timeout=5, clock=lambda: now[0])
        breaker.before_call()
        breaker.failure()
        now[0] = 5.0
        breaker.before_call()
        breaker.failure()
        self.assertEqual(breaker.state, CircuitBreaker.OPEN)

    def test_retry_delay_is_capped(self):
        delays = []
        outcomes = iter(("retry", "retry", "retry", "success"))
        call_with_retry(
            lambda: next(outcomes),
            CircuitBreaker(),
            lambda value: value == "retry",
            (OSError,),
            max_attempts=4,
            base_delay=10,
            max_delay=12,
            sleep=delays.append,
            jitter=lambda _low, _high: 1,
        )
        self.assertEqual(delays, [12, 12, 12])

    def test_non_retryable_exception_propagates_without_retries(self):
        calls = []
        with self.assertRaises(ValueError):
            call_with_retry(
                lambda: (calls.append(1), (_ for _ in ()).throw(ValueError("bad input")))[1],
                CircuitBreaker(),
                lambda _value: False,
                (OSError,),
                sleep=lambda _delay: self.fail("unexpected retry"),
            )
        self.assertEqual(len(calls), 1)

    def test_retryable_result_exhaustion_opens_circuit(self):
        breaker = CircuitBreaker(failure_threshold=1)
        result = call_with_retry(
            lambda: 503,
            breaker,
            lambda status: status == 503,
            (OSError,),
            max_attempts=2,
            sleep=lambda _delay: None,
            jitter=lambda _low, _high: 0,
        )
        self.assertEqual(result, 503)
        self.assertEqual(breaker.state, CircuitBreaker.OPEN)


if __name__ == "__main__":
    unittest.main()
