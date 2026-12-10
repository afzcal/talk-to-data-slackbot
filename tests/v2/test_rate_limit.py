from slackbot.v2.intake.rate_limit import RateLimiter


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_five_questions_a_minute_pass_and_the_sixth_waits():
    clock = Clock()
    limiter = RateLimiter(limit=5, window=60.0, clock=clock)
    for _ in range(5):
        assert limiter.check("U1") == 0
        clock.now += 1
    assert limiter.check("U1") == 55.0


def test_the_window_rolls_forward():
    clock = Clock()
    limiter = RateLimiter(limit=5, window=60.0, clock=clock)
    for _ in range(5):
        limiter.check("U1")
    clock.now += 60.0
    assert limiter.check("U1") == 0


def test_a_refused_question_does_not_count():
    clock = Clock()
    limiter = RateLimiter(limit=5, window=60.0, clock=clock)
    for _ in range(5):
        limiter.check("U1")
    for _ in range(3):
        assert limiter.check("U1") > 0
    clock.now += 60.0
    for _ in range(5):
        assert limiter.check("U1") == 0


def test_users_are_limited_separately():
    limiter = RateLimiter(limit=5, window=60.0, clock=Clock())
    for _ in range(5):
        limiter.check("U1")
    assert limiter.check("U1") > 0
    assert limiter.check("U2") == 0


def test_messages_without_a_user_are_not_limited():
    limiter = RateLimiter(limit=1, window=60.0, clock=Clock())
    assert limiter.check(None) == 0
    assert limiter.check(None) == 0
