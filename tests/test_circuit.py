from gateway.circuit import CLOSED, HALF_OPEN, OPEN, CircuitBreaker


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def test_opens_after_threshold_and_blocks():
    cb = CircuitBreaker(failure_threshold=3, cooldown_s=10, clock=Clock())
    for _ in range(3):
        cb.record_failure()
    assert cb.state == OPEN
    assert not cb.allow()


def test_success_resets_failure_count():
    cb = CircuitBreaker(failure_threshold=3, clock=Clock())
    cb.record_failure(), cb.record_failure(), cb.record_success(), cb.record_failure()
    assert cb.state == CLOSED


def test_half_open_allows_one_trial_then_closes_on_success():
    clock = Clock()
    cb = CircuitBreaker(failure_threshold=1, cooldown_s=10, clock=clock)
    cb.record_failure()
    clock.t = 10
    assert cb.allow() and cb.state == HALF_OPEN
    assert not cb.allow(), "only one trial request at a time"
    cb.record_success()
    assert cb.state == CLOSED and cb.allow()


def test_failed_trial_reopens():
    clock = Clock()
    cb = CircuitBreaker(failure_threshold=1, cooldown_s=10, clock=clock)
    cb.record_failure()
    clock.t = 10
    cb.allow()
    cb.record_failure()
    assert cb.state == OPEN
    clock.t = 15
    assert not cb.allow()
