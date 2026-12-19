import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from flask_artisan import DB, Clock
from flask_artisan.database import (
    Immutable,
    ImmutableModelError,
    Mapped,
    Model,
    create_immutable_trigger,
    drop_immutable_trigger,
)
from flask_artisan.database.immutable import immutable_trigger_sql


class ImmEntry(Immutable, Model):
    label: Mapped[str]


class ImmOffer(Immutable, Model):
    status: Mapped[str]
    note: Mapped[str | None]
    mutable = ("status",)


@pytest.fixture
def entry(db_app):
    db_app()
    return ImmEntry.create(label="a")


def stored(model, pk):
    DB.session.expire_all()
    return model.find(pk)


def test_create_and_read_work(entry):
    assert entry.id is not None
    assert stored(ImmEntry, entry.id).label == "a"


def test_save_of_an_existing_row_is_refused_and_changes_are_dropped(entry):
    entry.label = "b"
    with pytest.raises(ImmutableModelError, match="ajout seul"):
        entry.save()
    assert entry.label == "a"  # le changement refusé n'est pas resté en mémoire
    assert ImmEntry.count() == 1  # et une requête ne relève pas la même erreur (autoflush)
    assert stored(ImmEntry, entry.id).label == "a"


def test_unchanged_save_and_update_are_refused_too(entry):
    with pytest.raises(ImmutableModelError):
        entry.save()
    with pytest.raises(ImmutableModelError):
        entry.update(label="b")


def test_delete_and_hard_delete_always_raise(entry):
    with pytest.raises(ImmutableModelError):
        entry.delete()
    with pytest.raises(ImmutableModelError):
        entry._hard_delete()
    assert ImmEntry.count() == 1


def test_listener_stops_writes_that_bypass_save(entry):
    entry.label = "b"
    with pytest.raises(ImmutableModelError):
        DB.session.commit()
    DB.session.rollback()
    assert stored(ImmEntry, entry.id).label == "a"


def test_listener_stops_session_delete(entry):
    DB.session.delete(entry)
    with pytest.raises(ImmutableModelError):
        DB.session.commit()
    DB.session.rollback()
    assert ImmEntry.count() == 1


def test_mutable_whitelist_allows_only_listed_columns(db_app):
    db_app()
    offer = ImmOffer.create(status="pending", note="n")
    offer.update(status="accepted")
    assert stored(ImmOffer, offer.id).status == "accepted"

    offer.note = "changed"
    offer.status = "refused"
    with pytest.raises(ImmutableModelError, match="note"):
        offer.save()
    row = stored(ImmOffer, offer.id)
    assert (row.status, row.note) == ("accepted", "n")  # rien n'a été écrit, même pas status

    with pytest.raises(ImmutableModelError):
        offer.delete()


def test_mutable_models_keep_updated_at_moving(db_app):
    db_app()
    with Clock.freeze():
        offer = ImmOffer.create(status="pending")
        before = offer.updated_at
        Clock.travel(minutes=1)
        offer.update(status="done")
    assert offer.updated_at > before


# --- SQL du déclencheur (sans PostgreSQL) ---


def test_trigger_sql_shape():
    function, drop, create = immutable_trigger_sql("offers", ("status",))
    assert "flask_artisan_forbid_change" in function and "TG_ARGV" in function
    assert drop == 'DROP TRIGGER IF EXISTS "offers_immutable" ON "offers"'
    assert create.endswith("flask_artisan_forbid_change('status', 'updated_at')")
    assert 'BEFORE UPDATE OR DELETE ON "offers" FOR EACH ROW' in create
    _, _, plain = immutable_trigger_sql("offers")
    assert plain.endswith("flask_artisan_forbid_change()")


@pytest.mark.parametrize("bad", ["a b", 'a"b', "a;drop", "1a", "", "s.t"])
def test_trigger_sql_refuses_unsafe_identifiers(bad):
    with pytest.raises(ValueError, match="identifiant"):
        immutable_trigger_sql(bad)
    with pytest.raises(ValueError, match="identifiant"):
        immutable_trigger_sql("offers", (bad,))


def test_sql_has_no_driver_placeholders():
    # `%` et `:` seraient lus comme des paramètres par certains pilotes
    for statement in immutable_trigger_sql("offers", ("status",)):
        assert "%" not in statement
        assert ":" not in statement.replace("'", "").replace("::", "")


# --- PostgreSQL pour de vrai (si FLASK_ARTISAN_TEST_PG_URL est définie) ---

PG_URL = os.environ.get("FLASK_ARTISAN_TEST_PG_URL")
needs_pg = pytest.mark.skipif(not PG_URL, reason="FLASK_ARTISAN_TEST_PG_URL non définie")


@pytest.fixture
def pg():
    engine = create_engine(PG_URL)
    tables = [ImmEntry.__table__, ImmOffer.__table__]
    with engine.begin() as conn:
        for table in tables:
            table.drop(conn, checkfirst=True)
        for table in tables:
            table.create(conn)  # l'événement after_create pose le déclencheur
    yield engine
    with engine.begin() as conn:
        for table in tables:
            table.drop(conn, checkfirst=True)
    engine.dispose()


def raw(conn, sql):
    conn.execute(text(sql))


@needs_pg
def test_pg_trigger_refuses_raw_update_and_delete(pg):
    with pg.begin() as conn:
        raw(
            conn,
            "insert into imm_entries (label, created_at, updated_at) values ('a', now(), now())",
        )
    for sql in ("update imm_entries set label = 'b'", "delete from imm_entries"):
        with pytest.raises(DBAPIError, match="ajout seul"), pg.begin() as conn:
            raw(conn, sql)
    with pg.connect() as conn:
        assert conn.execute(text("select label from imm_entries")).scalar() == "a"


@needs_pg
def test_pg_trigger_allows_whitelisted_columns_only(pg):
    with pg.begin() as conn:
        raw(
            conn,
            "insert into imm_offers (status, note, created_at, updated_at) "
            "values ('p', 'n', now(), now())",
        )
        raw(conn, "update imm_offers set status = 'ok', updated_at = now()")
    with pytest.raises(DBAPIError, match="ajout seul"), pg.begin() as conn:
        raw(conn, "update imm_offers set note = 'x'")
    with pytest.raises(DBAPIError, match="ajout seul"), pg.begin() as conn:
        raw(conn, "delete from imm_offers")


@needs_pg
def test_pg_migration_helpers_are_idempotent_and_reversible(pg):
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    with pg.begin() as conn:
        raw(
            conn,
            "insert into imm_entries (label, created_at, updated_at) values ('a', now(), now())",
        )
        with Operations.context(MigrationContext.configure(conn)):
            drop_immutable_trigger("imm_entries")
        raw(conn, "update imm_entries set label = 'free'")  # plus protégée
        with Operations.context(MigrationContext.configure(conn)):
            create_immutable_trigger("imm_entries")
            create_immutable_trigger("imm_entries")  # deux fois : pas d'erreur
    with pytest.raises(DBAPIError, match="ajout seul"), pg.begin() as conn:
        raw(conn, "update imm_entries set label = 'b'")
