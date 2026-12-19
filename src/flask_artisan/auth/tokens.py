import hashlib
import math
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import String, delete, update

from flask_artisan.clock import Clock
from flask_artisan.database import Mapped, Model, column
from flask_artisan.database.model import _commit, _db

LAST_USED_THROTTLE = timedelta(minutes=1)


class PersonalAccessToken(Model):
    """Token d'API façon Sanctum : seule l'empreinte SHA-256 du secret est stockée."""

    # Pas de clé étrangère : la table des utilisateurs n'est pas figée par le framework.
    user_id: Mapped[int] = column(index=True)
    name: Mapped[str]
    token: Mapped[str] = column(String(64), unique=True)
    last_used_at: Mapped[datetime | None]

    fillable = ("user_id", "name", "token")
    hidden = ("token",)


def _utc(moment: datetime) -> datetime:
    return (
        moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment
    )  # SQLite : sans fuseau


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def issue_token(user_id: int, name: str) -> str:
    """Le token en clair : un secret opaque, dont seule l'empreinte est stockée (#86)."""
    secret = secrets.token_urlsafe(40)
    PersonalAccessToken.create(user_id=user_id, name=name, token=_digest(secret))
    return secret


def _lifetime(expiration) -> timedelta | None:
    if expiration is None:
        return None
    # bool est un int ; NaN et l'infini ne sont pas une durée. Jamais « sans expiration » en silence.
    if (
        isinstance(expiration, bool)
        or not isinstance(expiration, int | float)
        or not math.isfinite(expiration)
        or expiration <= 0
    ):
        from flask_artisan.auth.authenticatable import AuthenticationError

        raise AuthenticationError(
            f"expiration doit être un nombre de minutes strictement positif (reçu : {expiration!r})."
        )
    return timedelta(minutes=expiration)


def find_token(plain: str, expiration=None) -> PersonalAccessToken | None:
    """Le token correspondant à `plain`, sinon None.

    `expiration` : durée de vie en minutes depuis la création (None = sans limite) ; un token
    plus vieux est refusé et supprimé. Les tokens émis avant #86, au format `"<id>|<secret>"`,
    restent acceptés si l'id est bien celui de la ligne.

    Met à jour `last_used_at` au plus une fois par minute, et jamais si la session a des
    changements en attente (on ne valide pas le travail du handler à sa place).
    """
    lifetime = _lifetime(expiration)
    plain = plain or ""
    if not plain or len(plain) > 255:
        return None
    legacy_id, sep, secret = plain.rpartition("|")
    # isascii : "²".isdigit() est vrai ; 18 chiffres tiennent dans un BIGINT.
    if sep and (not (legacy_id.isascii() and legacy_id.isdigit()) or len(legacy_id) > 18):
        return None
    if not secret:
        return None
    db = _db()
    # Avant toute requête : une transaction ouverte ou des changements en attente
    # appartiennent au handler, on ne les valide pas à sa place.
    busy = db.session.in_transaction() or db.session.new or db.session.dirty or db.session.deleted
    with db.session.no_autoflush:
        # Par l'empreinte d'un secret à forte entropie : rien à deviner, rien à comparer en temps constant.
        row = PersonalAccessToken.where("token", _digest(secret)).first()
    if row is None or (sep and row.id != int(legacy_id)):
        return None
    now = Clock.now()
    if lifetime is not None and now - _utc(row.created_at) > lifetime:
        if not busy:
            db.session.execute(delete(PersonalAccessToken).where(PersonalAccessToken.id == row.id))
            _commit(db)
        return None
    last = None if row.last_used_at is None else _utc(row.last_used_at)
    if busy or (last is not None and now - last < LAST_USED_THROTTLE):
        return row
    # UPDATE direct : save() toucherait updated_at.
    db.session.execute(
        update(PersonalAccessToken).where(PersonalAccessToken.id == row.id).values(last_used_at=now)
    )
    _commit(db)
    return row
