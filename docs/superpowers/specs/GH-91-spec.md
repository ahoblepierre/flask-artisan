# GH-91 : modèles en ajout seul (immuables), avec déclencheurs PostgreSQL

Ticket : https://github.com/ahoblepierre/flask-artisan/issues/91

## Pourquoi

Bivri a six tables qui ne doivent jamais être modifiées ni supprimées (journal, historique des statuts, accords, preuves…). Le même code (refus dans `save()`/`delete()`, écouteurs SQLAlchemy, déclencheur PostgreSQL, tests) est écrit six fois.

## Design

```python
from flask_artisan.database import Immutable, Model

class DeliveryOffer(Immutable, Model):
    ...
    mutable = ("status",)      # liste blanche des colonnes de suivi qu'on accepte de modifier (défaut : aucune)
```

Quatre protections, de la plus proche de l'application à la plus proche des données :

1. **`save()`** sur une ligne déjà en base lève `ImmutableModelError`, sauf si seules des colonnes de `mutable` ont changé. Le refus annule les changements en mémoire (`expire`), pour qu'un autoflush ultérieur ne relève pas la même erreur. `update()` passe par `save()`.
2. **`delete()` et `_hard_delete()`** lèvent toujours `ImmutableModelError`.
3. **Écouteurs `before_update` / `before_delete`** (un seul, posé sur `Model` avec `propagate=True`, qui ne regarde que les `Immutable`) : mêmes règles pour les écritures qui contournent `save()` (`session.delete(obj)`, `obj.x = …; session.commit()`).
4. **Déclencheur PostgreSQL** `BEFORE UPDATE OR DELETE … FOR EACH ROW` : refuse même une requête SQL directe (y compris `Model.query().update/delete`, que les écouteurs ne voient pas). Il est créé automatiquement par `create_all()` (événement `after_create` de la table, seulement sur PostgreSQL), et par l'aide de migration :

```python
from flask_artisan.database import create_immutable_trigger, drop_immutable_trigger

def upgrade():
    op.create_table("delivery_offers", ...)
    create_immutable_trigger("delivery_offers", mutable=("status",))

def downgrade():
    drop_immutable_trigger("delivery_offers")
    op.drop_table("delivery_offers")
```

### Le déclencheur

Une fonction partagée `flask_artisan_forbid_change()` (créée par `CREATE OR REPLACE`, donc idempotente), et un déclencheur `<table>_immutable` par table. La fonction refuse tout `DELETE`, et tout `UPDATE` qui change une colonne autre que celles passées en argument : `to_jsonb(NEW) - allowed IS DISTINCT FROM to_jsonb(OLD) - allowed`, où `allowed` est `TG_ARGV` (PostgreSQL ≥ 10 ; `TG_ARGV` vaut NULL sans argument, d'où un `COALESCE`). Avec une liste `mutable`, `updated_at` s'y ajoute (le framework la met à jour à chaque `save()`).

Noms de table et de colonnes : identifiants simples seulement (`[A-Za-z_][A-Za-z0-9_]*`), sinon `ValueError` (ils sont insérés dans du SQL). Aucun `%` ni `:` dans le SQL émis (pas de collision avec les paramètres du pilote).

### `mutable` et `updated_at`

Avec `mutable` vide, `updated_at` n'est jamais modifiée (aucun `save()` sur une ligne existante n'aboutit). Avec `mutable` non vide, `updated_at` est modifiable en plus.

## Hors périmètre

- `TRUNCATE`, `DROP TABLE` et `ALTER TABLE` ne sont pas bloqués (la protection vise l'usage courant, pas un administrateur de base).
- MySQL et SQLite : pas de déclencheur, seules les protections Python s'appliquent (dit dans la doc).
- Un `UPDATE`/`DELETE` en masse par le `Builder` ou en SQL brut n'est arrêté que par le déclencheur PostgreSQL.
- Schémas PostgreSQL qualifiés (`schema.table`).

## Tests

`tests/orm/test_immutable.py` : les protections Python sur SQLite (création, `save`, `update`, `delete`, `_hard_delete`, écouteurs, liste blanche, `updated_at`) ; le SQL généré et le refus des noms invalides ; et, si `FLASK_ARTISAN_TEST_PG_URL` est définie, le déclencheur pour de vrai (UPDATE/DELETE SQL bruts refusés, colonne de la liste blanche acceptée, aide de migration, `create_all`). La CI démarre un PostgreSQL (service) et définit cette variable.
