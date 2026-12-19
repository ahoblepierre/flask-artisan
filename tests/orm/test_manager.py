import sys

import pytest
from conftest import project_modules
from sqlalchemy import text

from flask_artisan import DB, Route, ServiceProvider
from flask_artisan.database import DatabaseManager


def count(table="t"):
    return DB.session.execute(text(f"select count(*) from {table}")).scalar()


def create_table():
    DB.session.execute(text("create table t(x int)"))
    DB.session.commit()


def test_db_registered(db_app):
    app = db_app()
    assert app.make("db") is app.make(DatabaseManager)
    assert DB.engine.dialect.name == "sqlite"


def test_memory_shared_connection(db_app):
    db_app()
    create_table()
    DB.remove()
    assert count() == 0


def insert_without_commit():
    DB.session.execute(text("insert into t values (1)"))
    return "ok"


class InsertRoute(ServiceProvider):
    def boot(self):
        Route.get("/insert", insert_without_commit)


def test_session_removed_on_teardown(db_app):
    app = db_app("orm.test_manager.InsertRoute")
    create_table()
    assert app.test_client().get("/insert").status_code == 200
    assert count() == 0


def test_transaction_commits_and_rolls_back(db_app):
    db_app()
    create_table()
    db = DB
    with db.transaction():
        assert db.in_transaction()
        db.session.execute(text("insert into t values (1)"))
    assert not db.in_transaction()
    with pytest.raises(ValueError), db.transaction():
        db.session.execute(text("insert into t values (2)"))
        raise ValueError
    DB.remove()
    assert count() == 1


def test_nested_transaction_joins(db_app):
    db_app()
    create_table()
    with pytest.raises(ValueError), DB.transaction():
        with DB.transaction():
            DB.session.execute(text("insert into t values (1)"))
        assert DB.in_transaction()
        raise ValueError
    DB.remove()
    assert count() == 0


def test_two_apps_two_databases(db_app):
    a = db_app(database="a.sqlite", subdir="a")
    b = db_app(database="b.sqlite", subdir="b")
    with a.app_context():
        create_table()
    with b.app_context():
        assert not DB.engine.dialect.has_table(DB.session.connection(), "t")


AUTHOR = """from flask_artisan.database import Mapped, Model, has_many


class BootAuthor(Model):
    name: Mapped[str]
    books = has_many("BootBook")
"""

BOOK = """from flask_artisan.database import Mapped, Model, foreign_id


class BootBook(Model):
    title: Mapped[str]
    boot_author_id: Mapped[int] = foreign_id("boot_authors")
"""


def test_models_imported_at_boot(db_app, tmp_path):
    models = tmp_path / "app" / "models"
    models.mkdir(parents=True)
    (tmp_path / "app" / "__init__.py").write_text("")
    (models / "__init__.py").write_text("")
    (models / "boot_author.py").write_text(AUTHOR)
    (models / "boot_book.py").write_text(BOOK)
    with project_modules(tmp_path):
        db_app()
        assert "app.models.boot_book" in sys.modules
        author = sys.modules["app.models.boot_author"].BootAuthor
        assert author.with_("books").count() == 0


@pytest.fixture(params=[":memory:", "file.sqlite"])
def sqlite_app(request, db_app):
    """Les deux formes de SQLite : une connexion partagée en mémoire, et un fichier."""
    db_app(database=request.param)
    create_table()
    yield
    DB.remove()


def test_savepoint_is_rolled_back_with_the_outer_transaction(sqlite_app):
    with pytest.raises(RuntimeError), DB.transaction():
        with DB.session.begin_nested():
            DB.session.execute(text("insert into t values (1)"))
        raise RuntimeError
    DB.remove()
    assert count() == 0


def test_savepoint_content_is_kept_when_the_transaction_commits(sqlite_app):
    with DB.transaction(), DB.session.begin_nested():
        DB.session.execute(text("insert into t values (1)"))
    DB.remove()
    assert count() == 1


def test_a_failed_savepoint_rolls_back_alone(sqlite_app):
    with DB.transaction():
        DB.session.execute(text("insert into t values (1)"))
        with pytest.raises(RuntimeError), DB.session.begin_nested():
            DB.session.execute(text("insert into t values (2)"))
            raise RuntimeError
    DB.remove()
    assert count() == 1


def test_session_rollback_undoes_a_savepoint_without_transaction_block(sqlite_app):
    with DB.session.begin_nested():
        DB.session.execute(text("insert into t values (1)"))
    DB.session.rollback()
    DB.remove()
    assert count() == 0
