from gateway.ratelimit import RateLimiter, TokenBucket


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_burst_then_block():
    clock = Clock()
    b = TokenBucket(rate_per_min=60, burst=3, clock=clock)
    assert all(b.take().allowed for _ in range(3))
    d = b.take()
    assert not d.allowed and d.retry_after_s == 1


def test_refills_but_not_above_capacity():
    clock = Clock()
    b = TokenBucket(rate_per_min=30, burst=2, clock=clock)
    b.take(), b.take()
    clock.t += 2  # 0.5 tokens/s -> one token back
    assert b.take().allowed
    clock.t += 3600
    assert b.take().remaining == 1


def test_keys_are_independent():
    limiter = RateLimiter(clock=Clock())
    assert limiter.take("a", 60, 1).allowed
    assert limiter.take("b", 60, 1).allowed
    assert not limiter.take("a", 60, 1).allowed
