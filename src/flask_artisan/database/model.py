import inspect as pyinspect
import re
import uuid
from datetime import date, datetime, time, timezone
from typing import Any, ClassVar

from sqlalchemy import DDL, DateTime, Integer, MetaData, String, event, inspect, select
from sqlalchemy.orm import DeclarativeBase, Mapped, MappedColumn, mapped_column

from flask_artisan.clock import Clock
from flask_artisan.database import relations
from flask_artisan.database.immutable import immutable_trigger_sql
from flask_artisan.database.query import Builder, ModelNotFound

column = mapped_column

PROTECTED = frozenset({"id", "created_at", "updated_at", "deleted_at"})

# Méthodes publiques de Model (et du constructeur de requêtes) : interdites comme noms de colonne.
RESERVED = {
    "all",
    "count",
    "exists",
    "first",
    "force_delete",
    "only_trashed",
    "restore",
    "trashed",
    "with_trashed",
    "first_or_fail",
    "get",
    "latest",
    "limit",
    "offset",
    "or_where",
    "order_by",
    "pluck",
    "where",
    "where_in",
    "where_not_null",
    "where_null",
    "with_",
    "create",
    "delete",
    "fill",
    "find",
    "find_or_fail",
    "metadata",
    "query",
    "refresh",
    "registry",
    "save",
    "to_dict",
    "update",
}


class MassAssignmentError(Exception):
    pass


class ImmutableModelError(Exception):
    pass


class Model(DeclarativeBase):
    """Modèle façon Eloquent : `User.create(...)`, `user.save()`, `User.find(1)`."""

    # Contraintes nommées : indispensable au mode batch de SQLite et aux downgrades.
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )

    fillable: ClassVar[list | None] = None
    hidden: ClassVar[list] = []
    timestamps: ClassVar[bool] = True

    def __init_subclass__(cls, **kw):
        if not cls.__dict__.get("__abstract__", False):
            _prepare(cls)
        super().__init_subclass__(**kw)

    # --- classe : requêtes (chaque méthode démarre un Builder) ---

    @classmethod
    def query(cls) -> Builder:
        return Builder(cls)

    @classmethod
    def where(cls, col: str, *args) -> Builder:
        return cls.query().where(col, *args)

    @classmethod
    def or_where(cls, col: str, *args) -> Builder:
        return cls.query().or_where(col, *args)

    @classmethod
    def where_in(cls, col: str, values) -> Builder:
        return cls.query().where_in(col, values)

    @classmethod
    def where_null(cls, col: str) -> Builder:
        return cls.query().where_null(col)

    @classmethod
    def where_not_null(cls, col: str) -> Builder:
        return cls.query().where_not_null(col)

    @classmethod
    def order_by(cls, col: str, direction: str = "asc") -> Builder:
        return cls.query().order_by(col, direction)

    @classmethod
    def latest(cls, col: str = "created_at") -> Builder:
        return cls.query().latest(col)

    @classmethod
    def limit(cls, n: int) -> Builder:
        return cls.query().limit(n)

    @classmethod
    def offset(cls, n: int) -> Builder:
        return cls.query().offset(n)

    @classmethod
    def with_(cls, *relations: str) -> Builder:
        return cls.query().with_(*relations)

    @classmethod
    def get(cls) -> list:
        return cls.query().get()

    @classmethod
    def first(cls):
        return cls.query().first()

    @classmethod
    def first_or_fail(cls):
        return cls.query().first_or_fail()

    @classmethod
    def count(cls) -> int:
        return cls.query().count()

    @classmethod
    def exists(cls) -> bool:
        return cls.query().exists()

    @classmethod
    def pluck(cls, col: str) -> list:
        return cls.query().pluck(col)

    # --- classe ---

    @classmethod
    def create(cls, **attrs) -> "Model":
        return cls().fill(**attrs).save()

    @classmethod
    def find(cls, id: Any) -> "Model | None":
        return cls.query().where(inspect(cls).primary_key[0].key, id).first()

    @classmethod
    def find_or_fail(cls, id: Any) -> "Model":
        found = cls.find(id)
        if found is None:
            raise ModelNotFound(f"{cls.__name__} {id} introuvable.")
        return found

    @classmethod
    def all(cls) -> list:
        return cls.query().get()

    # --- instance ---

    def fill(self, **attrs) -> "Model":
        mapper = inspect(type(self))
        known = {a.key for a in mapper.attrs}
        protected = PROTECTED | {c.key for c in mapper.primary_key}
        protected |= set(getattr(self, "_unfillable", ()))  # crochet des mixins (HasUid)
        for key, value in attrs.items():
            if key in protected:
                continue
            if self.fillable is not None:
                if key in self.fillable:
                    setattr(self, key, value)
                continue
            if key not in known:
                raise MassAssignmentError(
                    f"{type(self).__name__} n'a pas d'attribut '{key}' : retirez-le ou "
                    "déclarez `fillable` pour ignorer les clés en trop."
                )
            setattr(self, key, value)
        return self

    def save(self) -> "Model":
        if self.timestamps:
            now = Clock.now()
            if getattr(self, "created_at", None) is None:
                self.created_at = now
            self.updated_at = now
        db = _db()
        db.session.add(self)
        _commit(db)
        return self

    def update(self, **attrs) -> "Model":
        return self.fill(**attrs).save()

    def delete(self) -> None:
        if isinstance(self, SoftDeletes):
            self.deleted_at = Clock.now()
            self.save()
            return
        self._hard_delete()

    def _hard_delete(self) -> None:
        db = _db()
        db.session.delete(db.session.merge(self) if inspect(self).detached else self)
        _commit(db)

    def refresh(self) -> "Model":
        cls = type(self)
        pk = inspect(cls).primary_key[0]
        stmt = select(cls).where(pk == getattr(self, pk.key))
        options = {"populate_existing": True, "include_trashed": True}
        return _db().session.scalars(stmt.execution_options(**options)).one()

    def to_dict(self, _seen: set | None = None) -> dict:
        """Colonnes moins `hidden`, plus les relations déjà chargées ; dates en ISO 8601."""
        seen = (_seen or set()) | {id(self)}
        state = inspect(self)
        data = {}
        hidden = [*self.hidden, *getattr(self, "_hidden_always", ())]  # crochet des mixins (HasUid)
        for attr in state.mapper.column_attrs:
            if attr.key not in hidden:
                data[attr.key] = _plain(getattr(self, attr.key))
        for rel in state.mapper.relationships:
            if rel.key in hidden or rel.key in state.unloaded:
                continue
            value = getattr(self, rel.key)
            if isinstance(value, Model):
                if id(value) not in seen:
                    data[rel.key] = value.to_dict(seen)
            elif value is None:
                data[rel.key] = None
            else:
                data[rel.key] = [v.to_dict(seen) for v in value if id(v) not in seen]
        return data


class SoftDeletes:
    """`delete()` remplit `deleted_at` ; les requêtes ignorent alors la ligne."""

    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None, sort_order=101
    )

    @classmethod
    def with_trashed(cls) -> Builder:
        return cls.query().with_trashed()

    @classmethod
    def only_trashed(cls) -> Builder:
        return cls.query().only_trashed()

    def trashed(self) -> bool:
        return self.deleted_at is not None

    def restore(self):
        self.deleted_at = None
        return self.save()

    def force_delete(self) -> None:
        self._hard_delete()


class Immutable:
    """Modèle en ajout seul : jamais modifié ni supprimé, hors des colonnes de `mutable`.

    Protégé par `save()`/`delete()`, par des écouteurs SQLAlchemy (écritures qui contournent
    `save()`) et, sous PostgreSQL, par un déclencheur (même le SQL direct). Voir
    `create_immutable_trigger` pour les migrations.
    """

    mutable: ClassVar[tuple] = ()  # colonnes de suivi qu'on accepte de modifier

    def __init_subclass__(cls, **kw):
        super().__init_subclass__(**kw)
        if "__table__" in cls.__dict__:  # pas pour une sous-classe qui partage la table
            for sql in immutable_trigger_sql(cls.__table__.name, cls.mutable):
                ddl = DDL(sql).execute_if(dialect="postgresql")
                event.listen(cls.__table__, "after_create", ddl)

    def _forbidden_changes(self) -> list:
        state = inspect(self)
        allowed = {*self.mutable, *(("updated_at",) if self.mutable else ())}
        changed = {
            a.key for a in state.mapper.column_attrs if state.attrs[a.key].history.has_changes()
        }
        return sorted(changed - allowed)

    def _refuse(self, what: str) -> ImmutableModelError:
        return ImmutableModelError(f"{type(self).__name__} est en ajout seul : {what}.")

    def save(self):
        if inspect(self).has_identity:
            forbidden = self._forbidden_changes()
            if forbidden or not self.mutable:
                db = _db()
                if inspect(self).persistent:
                    db.session.expire(self)  # sinon un autoflush relèverait la même erreur
                what = (
                    f"modification de {', '.join(forbidden)} refusée"
                    if forbidden
                    else ("une ligne existante ne se modifie pas")
                )
                raise self._refuse(what)
        return super().save()

    def delete(self):
        raise self._refuse("suppression refusée")

    def _hard_delete(self):
        raise self._refuse("suppression refusée")


@event.listens_for(Model, "before_update", propagate=True)
def _guard_immutable_update(mapper, connection, target):
    if isinstance(target, Immutable) and (forbidden := target._forbidden_changes()):
        raise target._refuse(f"modification de {', '.join(forbidden)} refusée")


@event.listens_for(Model, "before_delete", propagate=True)
def _guard_immutable_delete(mapper, connection, target):
    if isinstance(target, Immutable):
        raise target._refuse("suppression refusée")


def _new_uid() -> str:
    return str(uuid.uuid4())


class HasUid:
    """Identifiant public aléatoire : `uid` sort dans les réponses à la place de `id`.

    La clé entière reste la clé interne (relations, `find(id)`). `uid` est un UUID v4 en
    texte, unique, généré à l'insertion, et jamais affectable en masse.
    """

    uid: Mapped[str] = mapped_column(String(36), unique=True, default=_new_uid, sort_order=-90)

    _unfillable = ("uid",)
    _hidden_always = ("id",)

    @classmethod
    def find_by_uid(cls, uid):
        if not isinstance(uid, str):  # JSON du client : jamais une valeur inattendue vers la base
            return None
        return cls.query().where("uid", uid).first()

    @classmethod
    def find_by_uid_or_fail(cls, uid):
        found = cls.find_by_uid(uid)
        if found is None:
            raise ModelNotFound(f"{cls.__name__} {uid} introuvable.")
        return found


def _db():
    from flask_artisan.application import Application

    return Application.get_instance().make("db")


def _commit(db) -> None:
    if db.in_transaction():
        db.session.flush()
        return
    try:
        db.session.commit()
    except BaseException:
        db.session.rollback()  # sinon la session reste inutilisable (PendingRollbackError)
        raise


TIMESTAMPS = ("created_at", "updated_at", "deleted_at", "email_verified_at")


@event.listens_for(Model, "load", propagate=True)
def _aware_timestamps(target, context) -> None:
    """SQLite relit les dates sans fuseau : on les remet en UTC, comme à la création."""
    values = inspect(target).dict
    for name in TIMESTAMPS:
        value = values.get(name)
        if isinstance(value, datetime) and value.tzinfo is None:
            values[name] = value.replace(tzinfo=timezone.utc)


def _plain(value: Any) -> Any:
    return value.isoformat() if isinstance(value, (datetime, date, time)) else value


def _prepare(cls: type) -> None:
    """Avant le mapping : noms réservés, nom de table, id et timestamps par défaut."""
    for name in _declared_names(cls):
        if name in RESERVED:
            raise TypeError(
                f"{cls.__name__}.{name} : '{name}' est une méthode de Model, "
                "choisissez un autre nom de colonne ou de relation."
            )
    for name, value in list(cls.__dict__.items()):
        if isinstance(value, relations.Relation):
            setattr(cls, name, relations.build(cls, name, value, _snake))
    if "__tablename__" not in cls.__dict__:
        cls.__tablename__ = _table_name(cls.__name__)
    if not any(isinstance(v, MappedColumn) and v.column.primary_key for v in cls.__dict__.values()):
        cls.id = mapped_column(Integer, primary_key=True, sort_order=-100)
    if cls.timestamps:
        for name in ("created_at", "updated_at"):
            if name not in cls.__dict__:
                setattr(cls, name, mapped_column(DateTime(timezone=True), sort_order=100))


def _declared_names(cls: type) -> set:
    try:  # Python 3.14+ : annotations différées, lues sans les évaluer
        import annotationlib

        names = set(annotationlib.get_annotations(cls, format=annotationlib.Format.FORWARDREF))
    except ImportError:
        names = set(pyinspect.get_annotations(cls))
    declared = (MappedColumn, relations.Relation)
    return names | {k for k, v in cls.__dict__.items() if isinstance(v, declared)}


def _snake(class_name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", class_name).lower()


def _table_name(class_name: str) -> str:
    snake = _snake(class_name)
    if re.search(r"[^aeiou]y$", snake):
        return snake[:-1] + "ies"
    if re.search(r"(s|x|z|ch|sh)$", snake):
        return snake + "es"
    return snake + "s"


__all__ = ["HasUid", "Mapped", "MassAssignmentError", "Model", "SoftDeletes", "column"]
