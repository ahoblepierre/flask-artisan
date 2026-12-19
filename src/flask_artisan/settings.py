"""Réglages persistants : catalogue, bornes, cache, trace (#92). L'import enregistre la table."""

import json
import math
import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import String, Text

from flask_artisan.database import Mapped, Model, column

__all__ = ["SettingChanged", "SettingDef", "SettingError", "SettingRow", "SettingsManager"]

CACHE_KEY = "flask_artisan.settings"
_KEY = re.compile(r"[A-Za-z0-9_.-]{1,191}")
_TYPES = (bool, int, float, str)


class SettingError(ValueError):
    """Clé inconnue, mauvais type ou valeur hors bornes."""


@dataclass(frozen=True)
class SettingDef:
    """Une entrée du catalogue (`config/settings.py`). Le type est celui du défaut."""

    key: str
    label: str
    default: Any
    min: float | None = None
    max: float | None = None

    def __post_init__(self):
        if not isinstance(self.key, str) or not _KEY.fullmatch(self.key):
            raise ValueError(f"Réglage '{self.key}' : clé invalide (lettres, chiffres, _ . -).")
        if type(self.default) not in _TYPES:
            raise ValueError(f"Réglage '{self.key}' : le défaut doit être bool, int, float ou str.")
        if (self.min is not None or self.max is not None) and self.type not in (int, float):
            raise ValueError(f"Réglage '{self.key}' : min et max ne valent que pour un nombre.")
        if None not in (self.min, self.max) and self.min > self.max:
            raise ValueError(f"Réglage '{self.key}' : min dépasse max.")
        try:
            object.__setattr__(self, "default", self.check(self.default))
        except SettingError as exc:
            raise ValueError(f"Défaut invalide. {exc}") from exc

    @property
    def type(self) -> type:
        return type(self.default)

    def check(self, value):
        """La valeur au bon type et dans les bornes, sinon `SettingError`."""
        kind = self.type
        if kind is float:  # un entier convient, pas un booléen
            valid = isinstance(value, (int, float)) and not isinstance(value, bool)
        else:
            valid = type(value) is kind
        if not valid:
            raise SettingError(f"Réglage '{self.key}' : {kind.__name__} attendu, pas {value!r}.")
        if kind is float:
            value = float(value)
            if not math.isfinite(value):
                raise SettingError(f"Réglage '{self.key}' : {value!r} n'est pas un nombre fini.")
        if kind in (int, float):
            if self.min is not None and value < self.min:
                raise SettingError(
                    f"Réglage '{self.key}' : {value} est sous le minimum {self.min}."
                )
            if self.max is not None and value > self.max:
                raise SettingError(f"Réglage '{self.key}' : {value} dépasse le maximum {self.max}.")
        return value


@dataclass
class SettingChanged:
    """Émis dans la transaction de `set` : un écouteur y écrit sa trace d'audit."""

    key: str
    old: Any
    new: Any
    actor: Any = None
    reason: str | None = None


class SettingRow(Model):
    __tablename__ = "settings"

    key: Mapped[str] = column(String(191), unique=True)
    value: Mapped[str] = column(Text)  # JSON ; lu avec tolérance (valeur illisible = défaut)


class SettingsManager:
    def __init__(self, app):
        self._app = app
        self._indexed: tuple | None = None  # (liste du catalogue, index par clé)

    def catalog(self) -> list[SettingDef]:
        return list(self._index().values())

    def get(self, key: str):
        return self._effective(self._definition(key), self._stored())

    def all(self) -> dict:
        stored = self._stored()
        return {d.key: self._effective(d, stored) for d in self._index().values()}

    def set(self, key: str, value, actor=None, reason: str | None = None) -> None:
        definition = self._definition(key)
        value = definition.check(value)
        db = self._app.make("db")
        with db.transaction():
            row = SettingRow.where("key", key).first()
            old = self._effective(definition, {key: _decode(row.value)} if row else {})
            encoded = json.dumps(value)
            if row is None:
                SettingRow.create(key=key, value=encoded)
            else:
                row.update(value=encoded)
            # Après le commit : oublier avant laisserait un lecteur re-remplir l'ancienne valeur.
            db.after_commit(lambda: self._app.make("cache").forget(CACHE_KEY))
            self._app.make("events").dispatch(SettingChanged(key, old, value, actor, reason))

    # --- interne ---

    def _index(self) -> dict[str, SettingDef]:
        source = self._app.make("config").get("settings.catalog", [])
        if self._indexed is None or self._indexed[0] is not source:
            index = {}
            for definition in source:
                if definition.key in index:
                    raise ValueError(f"Réglage '{definition.key}' : doublon dans le catalogue.")
                index[definition.key] = definition
            self._indexed = (source, index)
        return self._indexed[1]

    def _definition(self, key: str) -> SettingDef:
        try:
            return self._index()[key]
        except KeyError:
            raise SettingError(
                f"Réglage '{key}' absent du catalogue (config/settings.py)."
            ) from None

    def _stored(self) -> dict:
        def load():
            rows = {row.key: _decode(row.value) for row in SettingRow.get()}
            return {key: value for key, value in rows.items() if value is not _BAD}

        return self._app.make("cache").remember_forever(CACHE_KEY, load)

    @staticmethod
    def _effective(definition: SettingDef, stored: dict):
        if definition.key in stored:
            try:
                return definition.check(stored[definition.key])
            except SettingError:
                pass  # hors bornes ou d'un autre type : le défaut
        return definition.default


_BAD = object()


def _decode(raw: str):
    try:
        return json.loads(raw)
    except ValueError:
        return _BAD
