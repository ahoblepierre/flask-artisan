from flask_artisan import Clock, RateLimiter


def test_window_reopens_with_the_simulated_clock(limiter_app):
    for _ in range(3):
        RateLimiter.hit("k", 60)
    assert RateLimiter.too_many_attempts("k", 3) is True
    assert RateLimiter.available_in("k") == 60
    Clock.travel(seconds=61)
    assert RateLimiter.too_many_attempts("k", 3) is False
    assert RateLimiter.attempts("k") == 0
