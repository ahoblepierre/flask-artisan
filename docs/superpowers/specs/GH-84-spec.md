# GH-84 : identifiant public (`uid`) pour les modèles

Ticket : https://github.com/ahoblepierre/flask-artisan/issues/84

## Pourquoi

Les modèles n'ont que l'identifiant entier, qui finit dans les URL et les réponses JSON : il est énumérable (`/users/1`, `/users/2`…) et dévoile le nombre de lignes.

## Objectif

Un mixin `HasUid` : un identifiant public aléatoire, qui sort dans les réponses à la place de l'`id`, et qu'on cherche avec `find_by_uid`.

## Design

```python
class Order(Model, HasUid):      # même écriture que SoftDeletes
    total: Mapped[int]
```

- Colonne `uid` : `String(36)`, UUID v4 en texte, **unique** (la contrainte crée l'index), générée à l'insertion (`default`). Placée juste après `id` dans la table.
- `id` n'est plus sérialisé : `to_dict` (donc les réponses JSON des controllers) l'omet, en plus des `hidden` du modèle. La clé primaire entière reste la clé interne : relations, clés étrangères, `find(id)`. Les colonnes de clé étrangère vers d'autres modèles (`user_id`) restent visibles, sauf si le modèle les met dans `hidden`.
- `find_by_uid(uid)` renvoie le modèle ou `None` ; `find_by_uid_or_fail(uid)` lève `ModelNotFound`. Une valeur qui n'est pas une chaîne (JSON du client) renvoie `None` sans interroger la base.
- `uid` n'est jamais affectable en masse (`fill`, `create`, `update`), même si le modèle le met dans `fillable` : un client ne choisit pas son identifiant.
- Deux crochets génériques, lus par `getattr` avec une valeur par défaut (donc sans toucher aux autres modèles) : `_unfillable` dans `Model.fill`, `_hidden_always` dans `Model.to_dict`. Ils fonctionnent quel que soit l'ordre des bases (`Model, HasUid` ou `HasUid, Model`).

## Hors périmètre

- Remplir `uid` pour des lignes existantes : à faire à la main dans la migration (documenté).
- Interdire la modification d'`uid` après l'insertion.
- UUID v7 / ULID (triables) ; v4 comme demandé.

## Tests

`tests/orm/test_has_uid.py` : génération (UUID v4, distincts), contrainte d'unicité, `to_dict` sans `id` et avec les `hidden` du modèle, `Model.hidden` non modifié, `find_by_uid` (trouvé, inconnu, non-chaîne), `find_by_uid_or_fail`, `uid` jamais affectable en masse (avec et sans `fillable`), réponse JSON d'une route, deux ordres de bases, avec `SoftDeletes`.

## Livraison

PR `feat/84-uid`, `Closes #84`. Doc `docs/base-de-donnees.md`, CHANGELOG (Ajouté).
