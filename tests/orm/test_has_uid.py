import uuid

import pytest
from sqlalchemy import inspect as sa_inspect

from flask_artisan import DB, Route, ServiceProvider
from flask_artisan.database import HasUid, Mapped, Model, ModelNotFound, SoftDeletes


class UidPost(Model, HasUid):
    title: Mapped[str]
    secret: Mapped[str | None]

    hidden = ["secret"]


class UidFirst(HasUid, Model):
    title: Mapped[str]


class UidTrashed(Model, HasUid, SoftDeletes):
    title: Mapped[str]


class UidOpen(Model, HasUid):
    title: Mapped[str]

    fillable = ["title", "uid"]


class PlainThing(Model):
    title: Mapped[str]


class UidRoutes(ServiceProvider):
    def boot(self):
        Route.get("/posts/<uid>", lambda uid: UidPost.find_by_uid_or_fail(uid))


@pytest.fixture
def app(db_app):
    return db_app("orm.test_has_uid.UidRoutes")


def test_uid_is_a_distinct_uuid4_generated_on_save(app):
    a, b = UidPost.create(title="a"), UidPost.create(title="b")
    assert uuid.UUID(a.uid).version == 4 and len(a.uid) == 36
    assert a.uid != b.uid


def test_uid_is_unique_and_indexed(app):
    uniques = sa_inspect(DB.engine).get_unique_constraints("uid_posts")
    assert ["uid"] in [u["column_names"] for u in uniques]


def test_to_dict_hides_id_and_the_models_hidden_columns(app):
    post = UidPost.create(title="a", secret="x")
    data = post.to_dict()
    assert "id" not in data and "secret" not in data
    assert data["uid"] == post.uid and data["title"] == "a"


def test_other_models_keep_their_id_and_hidden_untouched(app):
    assert UidOpen.hidden == [] and Model.hidden == []
    assert "id" in PlainThing.create(title="a").to_dict()


def test_json_response_exposes_uid_not_id(app):
    post = UidPost.create(title="a")
    body = app.test_client().get(f"/posts/{post.uid}").get_json()
    assert body["uid"] == post.uid and "id" not in body


def test_find_by_uid(app):
    post = UidPost.create(title="a")
    DB.remove()
    assert UidPost.find_by_uid(post.uid).id == post.id
    assert UidPost.find_by_uid(str(uuid.uuid4())) is None
    assert UidPost.find_by_uid("' or 1=1 --") is None


@pytest.mark.parametrize("bad", [None, 1, ["x"], {"a": 1}])
def test_find_by_uid_ignores_non_strings(app, bad):
    UidPost.create(title="a")
    assert UidPost.find_by_uid(bad) is None


def test_find_by_uid_or_fail(app):
    post = UidPost.create(title="a")
    assert UidPost.find_by_uid_or_fail(post.uid).id == post.id
    with pytest.raises(ModelNotFound):
        UidPost.find_by_uid_or_fail(str(uuid.uuid4()))


def test_uid_is_never_mass_assignable(app):
    chosen = str(uuid.uuid4())
    assert UidPost.create(title="a", uid=chosen, id=99).uid != chosen
    assert UidOpen.create(title="a", uid=chosen).uid != chosen  # même dans fillable
    post = UidPost.create(title="b")
    before = post.uid
    post.update(uid=chosen)
    assert post.uid == before


def test_works_whatever_the_order_of_the_bases(app):
    first = UidFirst.create(title="a")
    assert "id" not in first.to_dict() and UidFirst.find_by_uid(first.uid).id == first.id


def test_combines_with_soft_deletes(app):
    row = UidTrashed.create(title="a")
    assert "id" not in row.to_dict()
    row.delete()
    assert UidTrashed.find_by_uid(row.uid) is None
    assert UidTrashed.with_trashed().where("uid", row.uid).first().trashed()
