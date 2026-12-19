"""L'heure du framework : une seule horloge, que les tests peuvent figer ou avancer (#93)."""

import time
from datetime import datetime, timedelta, timezone


class _Scope:
    """Renvoyé par `freeze()` et `travel()` : `with` rétablit l'état d'avant la modification."""

    def __init__(self, before: tuple):
        self._before = before

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        Clock._frozen, Clock._offset = self._before


class Clock:
    """`Clock.now()` au lieu de `datetime.now()` ; en test, `Clock.freeze()` / `Clock.travel()`.

    L'état est global au processus (comme `time.time`) : `Clock.restore()` ou la sortie d'un
    `with` le rétablit. shortcut: pas de verrou, un test qui change l'heure depuis plusieurs
    threads en même temps n'est pas supporté.
    """

    _frozen: datetime | None = None
    _offset: timedelta = timedelta(0)

    @classmethod
    def now(cls) -> datetime:
        """L'heure courante, en UTC avec fuseau."""
        if cls._frozen is not None:
            return cls._frozen
        return datetime.fromtimestamp(time.time(), timezone.utc) + cls._offset

    @classmethod
    def time(cls) -> float:
        """L'heure courante en secondes Unix."""
        if cls._frozen is not None:
            return cls._frozen.timestamp()
        return time.time() + cls._offset.total_seconds()

    @classmethod
    def sleep(cls, seconds: float) -> None:
        """Dort pour de vrai ; sur une horloge figée, avance l'heure sans attendre."""
        if cls._frozen is not None:
            cls._frozen += timedelta(seconds=seconds)
        else:
            time.sleep(seconds)

    @classmethod
    def freeze(cls, at: datetime | None = None) -> _Scope:
        """Fige l'heure à `at` (un datetime avec fuseau) ; sans argument, à l'instant présent."""
        before = (cls._frozen, cls._offset)
        if at is None:
            at = cls.now()
        elif at.tzinfo is None:
            raise ValueError(
                "Clock.freeze() demande un datetime avec fuseau (un datetime naïf est ambigu)."
            )
        cls._frozen = at.astimezone(timezone.utc)
        return _Scope(before)

    @classmethod
    def travel(cls, **delta) -> _Scope:
        """Avance (ou recule, avec des valeurs négatives) : arguments de `timedelta`."""
        before = (cls._frozen, cls._offset)
        step = timedelta(**delta)
        if cls._frozen is not None:
            cls._frozen += step
        else:
            cls._offset += step
        return _Scope(before)

    @classmethod
    def restore(cls) -> None:
        """Retour à l'heure réelle."""
        cls._frozen, cls._offset = None, timedelta(0)
