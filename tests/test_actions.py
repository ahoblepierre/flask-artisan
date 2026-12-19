import pytest
from sqlalchemy import text

from flask_artisan import DB, Action, Application


class Greeter:
    def greet(self, name):
        return f"Bonjour {name}"


class Greet(Action):
    def __init__(self, greeter: Greeter):
        self.greeter = greeter

    def execute(self, name, punctuation="!"):
        return self.greeter.greet(name) + punctuation


def count():
    return DB.session.execute(text("select count(*) from t")).scalar()


@pytest.fixture
def table(db_app):
    app = db_app()
    DB.session.execute(text("create table t(x int)"))
    DB.session.commit()
    return app


def insert(x):
    DB.session.execute(text("insert into t values (:x)"), {"x": x})


def test_run_injects_constructor_and_passes_arguments(make_project):
    app = Application(make_project())
    assert Greet.run("Ada") == "Bonjour Ada!"
    assert Greet.run("Ada", punctuation="?") == "Bonjour Ada?"
    app.bind(Greeter, lambda app: type("Loud", (Greeter,), {"greet": lambda s, n: n.upper()})())
    assert Greet.run("ada") == "ADA!"


def test_execute_must_be_implemented(make_project):
    Application(make_project())
    with pytest.raises(NotImplementedError):
        Action.run()


def test_run_commits(table):
    class AddRow(Action):
        def execute(self, x):
            insert(x)
            assert DB.in_transaction()

    AddRow.run(1)
    DB.session.rollback()  # ce qui n'est pas validé disparaîtrait
    assert count() == 1
    assert not DB.in_transaction()


def test_run_rolls_back_and_reraises(table):
    class Fails(Action):
        def execute(self):
            insert(1)
            raise ValueError("boom")

    with pytest.raises(ValueError, match="boom"):
        Fails.run()
    assert count() == 0


def test_nested_action_joins_the_outer_transaction(table):
    class Inner(Action):
        def execute(self):
            insert(1)

    class Outer(Action):
        def execute(self):
            Inner.run()
            assert DB.in_transaction()  # l'intérieur n'a pas validé pour son compte
            raise ValueError("outer fails")

    with pytest.raises(ValueError):
        Outer.run()
    assert count() == 0


def test_run_inside_an_open_transaction_joins_it(table):
    class AddRow(Action):
        def execute(self):
            insert(1)

    with pytest.raises(ValueError), DB.transaction():
        AddRow.run()
        raise ValueError
    assert count() == 0


def test_non_transactional_action_opens_nothing(table):
    class Plain(Action):
        transactional = False

        def execute(self):
            return DB.in_transaction()

    assert Plain.run() is False


def test_after_run_gets_result_inside_the_transaction(table):
    seen = []

    class Audited(Action):
        def execute(self, x):
            insert(x)
            return "ok"

        def after_run(self, result, x):
            seen.append((result, x, DB.in_transaction()))
            insert(x + 100)

    assert Audited.run(1) == "ok"
    assert seen == [("ok", 1, True)]
    assert count() == 2


def test_failing_after_run_rolls_the_action_back(table):
    class BadAudit(Action):
        def execute(self):
            insert(1)

        def after_run(self, result):
            raise RuntimeError("audit down")

    with pytest.raises(RuntimeError):
        BadAudit.run()
    assert count() == 0
