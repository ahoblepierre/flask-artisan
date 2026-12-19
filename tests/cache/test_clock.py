import pytest

from flask_artisan import Cache, Clock
from flask_artisan.cache import LockTimeoutError

from .conftest import configure


@pytest.mark.parametrize("driver", ["array", "file"])
def test_ttl_follows_the_simulated_clock(cache_app, tmp_path, driver):
    configure(cache_app, tmp_path, default=driver)
    Cache.put("k", "v", 60)
    Clock.travel(seconds=59)
    assert Cache.get("k") == "v"
    Clock.travel(seconds=2)
    assert Cache.get("k") is None


def test_lock_block_times_out_on_a_frozen_clock_without_waiting(cache_app, tmp_path):
    configure(cache_app, tmp_path)
    Clock.freeze()
    assert Cache.lock("job", 60).get() is True
    with pytest.raises(LockTimeoutError):
        Cache.lock("job").block(2)  # Clock.sleep avance l'heure : la boucle se termine
