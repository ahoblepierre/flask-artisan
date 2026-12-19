# Horloge simulée

Pour tester une expiration (un token, une URL signée, une limite de débit, un cache, une tâche planifiée), inutile d'attendre : le framework lit l'heure par une seule horloge, `Clock`, que les tests peuvent figer ou avancer.

```python
from datetime import datetime, timezone

from flask_artisan import Cache, Clock

Clock.freeze(datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc))   # fige ; sans argument : fige maintenant
Clock.travel(minutes=5)                                          # avance ; valeurs négatives : recule
Clock.restore()                                                  # retour à l'heure réelle
```

`freeze` et `travel` servent aussi de gestionnaire de contexte : à la sortie, l'état d'avant est rétabli, et les blocs s'emboîtent.

```python
with Clock.freeze(datetime(2026, 1, 1, tzinfo=timezone.utc)):
    Cache.put("code", "1234", 60)         # expire dans 60 secondes
    with Clock.travel(minutes=2):
        assert Cache.get("code") is None  # sans attendre deux minutes
    assert Cache.get("code") == "1234"    # hors du bloc interne, l'heure figée est revenue
```

| Méthode | Rôle |
|---------|------|
| `Clock.now()` | l'heure courante, datetime UTC avec fuseau |
| `Clock.time()` | la même, en secondes Unix |
| `Clock.sleep(s)` | dort pour de vrai ; **sur une horloge figée, avance l'heure de `s` sans attendre** |
| `Clock.freeze(at=None)` | fige à `at` (datetime **avec fuseau**, sinon `ValueError`) |
| `Clock.travel(**delta)` | avance ou recule (arguments de `timedelta`) ; sur une horloge réelle, le temps continue de couler |
| `Clock.restore()` | retour à l'heure réelle |

## Ce qui suit l'horloge

Les URL signées (`expires`), la [limitation de débit](limitation-de-debit.md), le [cache](cache.md) (durée de vie des pilotes `array` et `file`, attente de `Cache.lock(...).block()`), les [tâches planifiées](planification.md) (`schedule:run`, `schedule:work`), l'expiration des tokens d'API, les liens de réinitialisation de mot de passe et de vérification d'e-mail, les dates `created_at`, `updated_at` et `deleted_at` des modèles, et `read_at` des notifications.

Dans votre propre code, appelez `Clock.now()` à la place de `datetime.now(timezone.utc)` pour que vos tests puissent le figer aussi.

## Ne pas laisser l'heure figée

L'état est global au processus : un test qui fige l'heure et ne la restaure pas la laisse figée pour les suivants. Préférez `with Clock.freeze(...)`, ou restaurez dans une fixture :

```python
@pytest.fixture(autouse=True)
def reset_clock():
    yield
    Clock.restore()
```

Le `tests/conftest.py` du squelette le fait déjà.

## Limites

- **Redis** : la durée de vie d'une clé est gérée par le serveur Redis, que `Clock` ne pilote pas. Avec le pilote `redis`, un test d'expiration doit attendre, ou utiliser `fakeredis`.
- Le cookie de session de Flask (sa durée de validité) lit l'heure de son côté.
- Les identifiants `uuid7()` des notifications lisent l'heure réelle : ils restent croissants même sur une horloge figée.
- L'état n'est pas protégé contre plusieurs threads qui changent l'heure en même temps.
