import hashlib
import re

import pytest

from flask_artisan import DB
from flask_artisan.auth import Authenticatable, HasApiTokens, PersonalAccessToken, find_token
from flask_artisan.database import Mapped, Model


class ATokenUser(Authenticatable, HasApiTokens, Model):
    email: Mapped[str]
    password: Mapped[str | None]


def row_of(plain):
    return PersonalAccessToken.where("token", hashlib.sha256(plain.encode()).hexdigest()).first()


@pytest.fixture
def user(db_app):
    app = db_app()
    with app.app_context():
        yield ATokenUser.create(email="a@x", password="secret")


def test_create_token_stores_only_hash(user):
    plain = user.create_token("mobile")
    assert re.fullmatch(r"[A-Za-z0-9_-]{40,}", plain)  # opaque : pas d'id
    row = row_of(plain)
    assert row.user_id == user.id and row.name == "mobile"
    assert row.token == hashlib.sha256(plain.encode()).hexdigest()
    assert plain not in row.token


def test_find_token_returns_row_and_touches_last_used(user):
    plain = user.create_token("mobile")
    found = find_token(plain)
    assert found.user_id == user.id
    DB.remove()
    assert PersonalAccessToken.find(found.id).last_used_at is not None


@pytest.mark.parametrize(
    "plain",
    ["abc", "1|", "x|y", "999|secret", "", "WRONG", "²|x", "99999999999999999999999|x", "x" * 300],
)
def test_find_token_rejects_malformed(user, plain):
    user.create_token("mobile")
    if plain == "WRONG":
        plain = "wrong"
    assert find_token(plain) is None


def test_revoked_token_is_rejected(user):
    plain = user.create_token("mobile")
    row_of(plain).delete()
    assert find_token(plain) is None


def test_tokens_lists_user_tokens(user):
    other = ATokenUser.create(email="b@x", password="secret")
    user.create_token("a")
    user.create_token("b")
    other.create_token("c")
    assert len(user.tokens().get()) == 2


def test_current_access_token_defaults_to_none(user):
    assert user.current_access_token() is None


def test_hard_deleting_user_revokes_tokens(user):
    plain = user.create_token("mobile")
    user.delete()
    assert find_token(plain) is None
    assert PersonalAccessToken.count() == 0


def _set_last_used(token_id, value):
    from sqlalchemy import update

    DB.session.execute(
        update(PersonalAccessToken)
        .where(PersonalAccessToken.id == token_id)
        .values(last_used_at=value)
    )
    DB.session.commit()
    DB.remove()


def test_last_used_at_is_throttled_to_one_minute(user):
    from datetime import datetime, timedelta, timezone

    plain = user.create_token("mobile")
    token_id = row_of(plain).id
    recent = datetime.now(timezone.utc) - timedelta(seconds=30)
    _set_last_used(token_id, recent)
    find_token(plain)
    DB.remove()
    stored = PersonalAccessToken.find(token_id).last_used_at
    assert stored.replace(tzinfo=None) == recent.replace(tzinfo=None)

    _set_last_used(token_id, recent - timedelta(minutes=2))
    find_token(plain)
    DB.remove()
    stored = PersonalAccessToken.find(token_id).last_used_at.replace(tzinfo=timezone.utc)
    assert stored > recent


def test_find_token_never_commits_pending_changes(user):
    plain = user.create_token("mobile")
    user.email = "changed@x"  # modifié, pas sauvé
    assert find_token(plain) is not None
    DB.remove()  # fin de requête : rollback de ce qui n'a pas été sauvé
    assert ATokenUser.find(user.id).email == "a@x"


def test_legacy_id_secret_format_still_works_with_the_right_id(user):
    plain = user.create_token("mobile")
    row = row_of(plain)
    assert find_token(f"{row.id}|{plain}").id == row.id
    assert find_token(f"{row.id + 1}|{plain}") is None
    assert find_token(f"abc|{plain}") is None


def _age(plain, **delta):
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import update

    token_id = row_of(plain).id
    DB.session.execute(
        update(PersonalAccessToken)
        .where(PersonalAccessToken.id == token_id)
        .values(created_at=datetime.now(timezone.utc) - timedelta(**delta))
    )
    DB.session.commit()
    DB.remove()
    return token_id


def test_token_without_expiration_never_expires(user):
    plain = user.create_token("mobile")
    _age(plain, days=3650)
    assert find_token(plain) is not None
    assert find_token(plain, expiration=None) is not None


def test_token_within_its_lifetime_is_accepted(user):
    plain = user.create_token("mobile")
    _age(plain, minutes=30)
    assert find_token(plain, expiration=60) is not None


def test_expired_token_is_refused_and_deleted(user):
    plain = user.create_token("mobile")
    token_id = _age(plain, minutes=61)
    assert find_token(plain, expiration=60) is None
    DB.remove()
    assert PersonalAccessToken.find(token_id) is None
    assert find_token(plain) is None  # supprimé : même sans durée


def test_using_a_token_does_not_extend_its_lifetime(user):
    plain = user.create_token("mobile")
    _age(plain, minutes=50)
    assert find_token(plain, expiration=60) is not None  # met last_used_at à jour
    DB.remove()
    _age(plain, minutes=61)
    assert find_token(plain, expiration=60) is None


@pytest.mark.parametrize("bad", [0, -5, "60", True, float("nan")])
def test_invalid_expiration_is_a_developer_error(user, bad):
    from flask_artisan.auth import AuthenticationError

    plain = user.create_token("mobile")
    with pytest.raises(AuthenticationError, match="expiration"):
        find_token(plain, expiration=bad)


def test_token_expires_with_the_simulated_clock(user):
    from flask_artisan import Clock

    plain = user.create_token("mobile")
    Clock.travel(minutes=59)
    assert find_token(plain, expiration=60) is not None
    Clock.travel(minutes=2)
    assert find_token(plain, expiration=60) is None
