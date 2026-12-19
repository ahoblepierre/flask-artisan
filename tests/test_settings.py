import math

import pytest
from sqlalchemy import text

from flask_artisan import DB, Cache, Event, Setting
from flask_artisan.settings import SettingChanged, SettingDef, SettingError, SettingRow

CATALOG = """
from flask_artisan.settings import SettingDef

config = {
    "catalog": [
        SettingDef("cash.limit", "Plafond", 100000, min=0, max=1000000),
        SettingDef("ratio", "Ratio", 0.5, min=0, max=1),
        SettingDef("maintenance", "Maintenance", False),
        SettingDef("banner", "Bannière", ""),
    ],
}
"""


@pytest.fixture
def app(db_app):
    app = db_app(configs={"settings": CATALOG})
    app.make("config").set("cache", {"default": "array", "stores": {"array": {"driver": "array"}}})
    return app


def put_raw(key, raw):
    DB.session.execute(
        text(
            "insert into settings (key, value, created_at, updated_at) "
            "values (:k, :v, current_timestamp, current_timestamp)"
        ),
        {"k": key, "v": raw},
    )
    DB.session.commit()
    Cache.flush()


def test_defaults_until_set(app):
    assert Setting.get("cash.limit") == 100000
    assert Setting.get("ratio") == 0.5
    assert Setting.get("maintenance") is False
    assert Setting.get("banner") == ""


def test_set_then_get_survives_a_cold_cache(app):
    Setting.set("cash.limit", 250000)
    Cache.flush()
    assert Setting.get("cash.limit") == 250000
    Setting.set("cash.limit", 300000)  # mise à jour de la même ligne
    assert SettingRow.count() == 1
    assert Setting.get("cash.limit") == 300000


def test_all_merges_defaults_and_stored_values(app):
    Setting.set("banner", "Bonjour")
    values = Setting.all()
    assert values == {"cash.limit": 100000, "ratio": 0.5, "maintenance": False, "banner": "Bonjour"}
    assert [d.key for d in Setting.catalog()] == ["cash.limit", "ratio", "maintenance", "banner"]


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("cash.limit", -1),
        ("cash.limit", 1000001),
        ("cash.limit", "100"),
        ("cash.limit", True),
        ("cash.limit", 1.5),
        ("cash.limit", None),
        ("ratio", 2),
        ("ratio", math.nan),
        ("ratio", math.inf),
        ("ratio", True),
        ("maintenance", 1),
        ("banner", 5),
        ("unknown", 1),
    ],
)
def test_set_refuses_and_writes_nothing(app, key, value):
    with pytest.raises(SettingError):
        Setting.set(key, value)
    assert SettingRow.count() == 0


def test_bounds_are_inclusive_and_float_accepts_int(app):
    Setting.set("cash.limit", 0)
    Setting.set("cash.limit", 1000000)
    Setting.set("ratio", 1)
    assert Setting.get("ratio") == 1.0 and isinstance(Setting.get("ratio"), float)


@pytest.mark.parametrize("raw", ["not json", '"100"', "5000000", "-3", "true", "null", "[1]"])
def test_get_falls_back_to_default_for_bad_stored_values(app, raw):
    put_raw("cash.limit", raw)
    assert Setting.get("cash.limit") == 100000


def test_get_unknown_key_raises(app):
    with pytest.raises(SettingError, match="catalogue"):
        Setting.get("nope")


def test_cache_is_invalidated_on_write(app):
    assert Setting.get("cash.limit") == 100000  # le cache est rempli
    Setting.set("cash.limit", 5)
    assert Setting.get("cash.limit") == 5


def test_cache_is_not_invalidated_if_the_transaction_rolls_back(app):
    Setting.set("cash.limit", 7)
    assert Setting.get("cash.limit") == 7
    with pytest.raises(RuntimeError), DB.transaction():
        Setting.set("cash.limit", 8)
        raise RuntimeError
    assert Cache.has("flask_artisan.settings")  # annulé : le cache n'a même pas été vidé
    assert Setting.get("cash.limit") == 7
    Cache.flush()
    assert Setting.get("cash.limit") == 7


def test_set_dispatches_the_event_with_old_and_new_values(app):
    with Event.fake() as events:
        Setting.set("cash.limit", 10, actor="ada", reason="test")
        Setting.set("cash.limit", 20)
    first, second = events._recorded
    assert isinstance(first, SettingChanged)
    assert (first.key, first.old, first.new, first.actor, first.reason) == (
        "cash.limit",
        100000,
        10,
        "ada",
        "test",
    )
    assert (second.old, second.new, second.actor, second.reason) == (10, 20, None, None)


def test_event_listener_runs_inside_the_transaction(app):
    seen = []
    Event.listen(SettingChanged, lambda e: seen.append(DB.in_transaction()))
    Setting.set("banner", "x")
    assert seen == [True]


def test_failing_listener_rolls_the_setting_back(app):
    def boom(event):
        raise RuntimeError("audit down")

    Event.listen(SettingChanged, boom)
    with pytest.raises(RuntimeError):
        Setting.set("banner", "x")
    Event.forget(SettingChanged)
    assert Setting.get("banner") == ""
    assert SettingRow.count() == 0


def test_no_event_for_a_refused_value(app):
    with Event.fake() as events, pytest.raises(SettingError):
        Setting.set("cash.limit", -1)
    assert events._recorded == []


@pytest.mark.parametrize(
    "bad",
    [
        lambda: SettingDef("bad key", "x", 1),
        lambda: SettingDef("", "x", 1),
        lambda: SettingDef("a" * 192, "x", 1),
        lambda: SettingDef("a", "x", 5, min=10),
        lambda: SettingDef("a", "x", 5, min=10, max=1),
        lambda: SettingDef("a", "x", "s", min=0),
        lambda: SettingDef("a", "x", True, max=1),
        lambda: SettingDef("a", "x", None),
        lambda: SettingDef("a", "x", [1]),
        lambda: SettingDef("a", "x", math.nan),
    ],
)
def test_catalog_entries_are_checked(bad):
    with pytest.raises(ValueError):
        bad()


def test_duplicate_keys_are_refused(app):
    app.make("config").set(
        "settings", {"catalog": [SettingDef("a", "A", 1), SettingDef("a", "B", 2)]}
    )
    with pytest.raises(ValueError, match="doublon"):
        Setting.get("a")
