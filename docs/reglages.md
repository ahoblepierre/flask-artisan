# Réglages persistants

Pour ce qui change **pendant que l'application tourne** : un plafond, un délai, un barème, un mode maintenance. Le `.env` et `config/` se modifient au déploiement ; un réglage se modifie depuis une page d'administration, avec une valeur par défaut, des bornes qu'on ne peut pas dépasser, et une trace de chaque changement.

## Le catalogue

Déclarez les réglages dans `config/settings.py` :

```python
from flask_artisan.settings import SettingDef

config = {
    "catalog": [
        SettingDef("cash.limit", "Plafond d'encaissement", default=100_000, min=0, max=1_000_000),
        SettingDef("grace.days", "Délai de grâce (jours)", default=3, min=0, max=30),
        SettingDef("maintenance", "Mode maintenance", default=False),
    ],
}
```

Le type est celui du défaut : `bool`, `int`, `float` ou `str`. Il est strict (`True` n'est pas un entier, `"100"` n'est pas un `int` ; un `float` accepte un entier). `min` et `max` sont inclusifs et ne valent que pour les nombres. Un catalogue invalide (clé mal formée, défaut hors bornes, doublon) lève `ValueError` au démarrage.

La table `settings` n'existe que pour les projets qui déclarent un catalogue. Après avoir créé `config/settings.py`, lancez `flask make:migration "create settings"` puis `flask migrate`.

## Lire et écrire

```python
from flask_artisan import Setting

Setting.get("cash.limit")      # 100000 tant que personne n'y a touché
Setting.set("cash.limit", 250_000, actor=admin, reason="Accord du 12/12")
Setting.all()                  # {"cash.limit": 250000, "grace.days": 3, "maintenance": False}
Setting.catalog()              # la liste des SettingDef : libellé, défaut, bornes (pour un écran d'admin)
```

- `get` renvoie la valeur en base si elle est du bon type et dans les bornes, sinon **le défaut** : ligne absente, valeur illisible, ou ancienne valeur que vous avez depuis rendue invalide en resserrant les bornes. Une clé absente du catalogue lève `SettingError`.
- `set` refuse (`SettingError`, rien n'est écrit) une clé inconnue, un mauvais type ou une valeur hors bornes.

## La trace : l'événement `SettingChanged`

Chaque `set` réussi émet `SettingChanged(key, old, new, actor, reason)` **dans la transaction**. Écrivez la trace d'audit dans un [écouteur](evenements.md) :

```python
from flask_artisan.settings import SettingChanged

def log_change(event: SettingChanged):
    AuditEntry.create(
        what=f"réglage {event.key}", before=event.old, after=event.new,
        actor_id=event.actor.id, reason=event.reason,
    )

Event.listen(SettingChanged, log_change)
```

Comme l'écouteur tourne dans la transaction, la trace est validée avec le réglage ou pas du tout, et un écouteur qui lève annule le changement. Le framework n'impose aucun journal : `actor` et `reason` sont transmis tels quels, et rien d'autre ne les enregistre.

## Cache

Les valeurs de la table sont gardées dans le [cache](cache.md) (store par défaut) : un `get` ne fait pas de requête. Le cache est vidé **après** le commit de `set`.

Avec le pilote `array`, le cache est propre à chaque processus : plusieurs workers ne se voient pas et gardent l'ancienne valeur jusqu'au redémarrage. Utilisez `file` (le défaut du squelette) ou `redis` dès qu'il y a plusieurs processus.

## Limites

- Quatre types seulement. Pour un montant, un entier en centimes évite les erreurs d'arrondi.
- Pas de retour au défaut par une méthode : `Setting.set(key, default)` fait pareil.
- Si deux processus créent le même réglage pour la première fois au même instant, le second échoue sur l'unicité de la clé.
- Un écran d'administration n'est pas fourni : `Setting.catalog()` donne de quoi le construire.
