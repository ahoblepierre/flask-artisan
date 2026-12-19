# GH-92 : réglages persistants avec catalogue, bornes et trace

Ticket : https://github.com/ahoblepierre/flask-artisan/issues/92

## Pourquoi

Le framework lit sa configuration dans `.env` et `config/`. Rien pour des réglages qui changent à l'exécution (plafonds, délais, barèmes) : modifiables par l'administration, avec défaut, bornes absolues et trace de chaque changement. Bivri a codé `Settings.get/set` (table, catalogue, repli sur le défaut).

## Design

Le catalogue se déclare dans `config/settings.py` :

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

```python
from flask_artisan import Setting

Setting.get("cash.limit")                                  # 100000 tant que personne n'y a touché
Setting.set("cash.limit", 250_000, actor=admin, reason="Accord du 12/12")
Setting.all()                                              # {clé: valeur effective}
Setting.catalog()                                          # les SettingDef (libellé, bornes) : pour un écran d'admin
```

- **Types** : déduits du défaut (`bool`, `int`, `float`, `str`) et **stricts** : `True` n'est pas un entier, un `str` n'est pas un `int` ; un `float` accepte un entier (converti). `min`/`max` (inclusifs) seulement pour `int` et `float` ; NaN et l'infini refusés.
- **Catalogue vérifié** (erreur du développeur, `ValueError`) : à la construction de chaque `SettingDef` (donc au démarrage, le fichier de config étant chargé au boot) pour la clé valide (`[A-Za-z0-9_.-]`, 191 caractères au plus), le défaut du bon type et dans les bornes, `min`/`max` seulement sur un nombre, `min <= max` ; et à la première lecture pour les doublons de clé.
- **`get(key)`** : la valeur en base si elle est du bon type et dans les bornes ; sinon le défaut (ligne absente, JSON illisible, mauvais type, hors bornes). Une clé hors catalogue lève `SettingError`.
- **`set(key, value, actor=None, reason=None)`** : refuse (`SettingError`, rien d'écrit) une clé inconnue, un mauvais type ou une valeur hors bornes. Sinon, dans `DB.transaction()` : écrit (ou met à jour) la ligne, puis émet `SettingChanged(key, old, new, actor, reason)` **dans la transaction**. Une trace d'audit écrite par un écouteur est donc validée avec le réglage ou pas du tout, et un écouteur qui lève annule le changement. Pas de mécanisme d'audit dans le framework (#85 reste ouverte).
- **Cache** : toutes les valeurs de la table sont gardées dans le store par défaut du [cache](cache.md) (`remember_forever`), invalidé **après le commit** (`DB.after_commit`) : un lecteur concurrent ne peut pas re-remplir le cache avec l'ancienne valeur avant la validation. Avec le pilote `array` (un cache par processus), les autres processus gardent l'ancienne valeur : utilisez `file` ou `redis` pour plusieurs workers (le défaut du squelette est `file`).
- **Table** `settings` (`key` unique, `value` en JSON, horodatages), modèle `SettingRow`. Son import enregistre la table : le module n'est importé que si `config/settings.py` déclare un catalogue (la table n'existe pas pour les autres projets), et `flask make:migration` la voit alors.

## Hors périmètre

- Types complexes (listes, dictionnaires, énumérations, décimaux exacts) : `str` et `int` couvrent les montants en centimes.
- Surcharge par environnement, réglages par utilisateur ou par tenant, mise en forme/édition (écran d'admin).
- Retour au défaut par une méthode `reset` : `set(key, default)` fait pareil.
- Deux premières écritures simultanées de la même clé : la seconde échoue sur l'unicité (`IntegrityError`).

## Tests

`tests/test_settings.py` : défauts, écriture et lecture (même cache vidé), refus (clé, type, bornes) sans écriture, repli sur le défaut pour une ligne corrompue/de mauvais type/hors bornes, cache invalidé à l'écriture et après commit seulement, événement (contenu, atomicité avec une trace, annulation par un écouteur), vérification du catalogue.
