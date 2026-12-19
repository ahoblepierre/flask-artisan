import time
from datetime import datetime, timedelta, timezone

import pytest

from flask_artisan import Clock

AT = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


def test_now_is_utc_aware_and_real_by_default():
    assert Clock.now().tzinfo is not None
    assert abs(Clock.now() - datetime.now(timezone.utc)) < timedelta(seconds=1)
    assert abs(Clock.time() - time.time()) < 1


def test_freeze_stops_time():
    Clock.freeze(AT)
    assert Clock.now() == AT
    assert Clock.time() == AT.timestamp()
    time.sleep(0.01)
    assert Clock.now() == AT


def test_freeze_without_argument_freezes_now():
    Clock.freeze()
    first = Clock.now()
    time.sleep(0.01)
    assert Clock.now() == first


def test_freeze_converts_to_utc_and_refuses_naive_datetimes():
    paris = timezone(timedelta(hours=2))
    Clock.freeze(datetime(2026, 1, 1, 14, 0, tzinfo=paris))
    assert Clock.now() == AT and Clock.now().utcoffset() == timedelta(0)
    with pytest.raises(ValueError, match="fuseau"):
        Clock.freeze(datetime(2026, 1, 1, 12, 0))


def test_travel_moves_a_frozen_clock():
    Clock.freeze(AT)
    Clock.travel(minutes=5)
    assert Clock.now() == AT + timedelta(minutes=5)
    Clock.travel(minutes=-10)
    assert Clock.now() == AT - timedelta(minutes=5)


def test_travel_on_a_running_clock_shifts_it_and_time_keeps_flowing():
    Clock.travel(hours=1)
    first = Clock.now()
    assert timedelta(minutes=59) < first - datetime.now(timezone.utc) < timedelta(minutes=61)
    time.sleep(0.02)
    assert Clock.now() > first


def test_restore_returns_to_real_time():
    Clock.freeze(AT)
    Clock.travel(days=3)
    Clock.restore()
    assert abs(Clock.now() - datetime.now(timezone.utc)) < timedelta(seconds=1)


def test_freeze_and_travel_work_as_context_managers_that_nest():
    with Clock.freeze(AT):
        with Clock.travel(minutes=5):
            assert Clock.now() == AT + timedelta(minutes=5)
        assert Clock.now() == AT  # l'état d'avant, pas l'heure réelle
    assert abs(Clock.now() - datetime.now(timezone.utc)) < timedelta(seconds=1)


def test_sleep_on_a_frozen_clock_advances_it_without_waiting():
    Clock.freeze(AT)
    started = time.perf_counter()
    Clock.sleep(3600)
    assert time.perf_counter() - started < 0.5
    assert Clock.now() == AT + timedelta(hours=1)


def test_sleep_on_a_running_clock_really_sleeps(monkeypatch):
    slept = []
    monkeypatch.setattr(time, "sleep", slept.append)
    Clock.sleep(2.5)
    assert slept == [2.5]
