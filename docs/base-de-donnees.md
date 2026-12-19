# Base de données

L'API est façon Eloquent. Le SQL de chaque base est délégué à SQLAlchemy 2, et les migrations à Alembic. On choisit la base dans `.env` :

```
DB_CONNECTION=sqlite      # sqlite (par défaut, rien à installer), mysql, mariadb, pgsql
DB_HOST=127.0.0.1
DB_DATABASE=blog
```

Pilotes : `pip install "flask-artisan[pgsql]"` (PostgreSQL) ou `"flask-artisan[mysql]"` (MySQL et MariaDB).

## Modèles

```python
from flask_artisan.database import (
    Mapped, Model, SoftDeletes, belongs_to, belongs_to_many, column, foreign_id, has_many,
)


class User(Model, SoftDeletes):           # table "users", id, created_at, updated_at, deleted_at
    name: Mapped[str]
    email: Mapped[str] = column(unique=True)
    password: Mapped[str]
    posts = has_many("Post")              # cherche Post.user_id
    fillable = ["name", "email", "password"]
    hidden = ["password"]


class Post(Model):
    title: Mapped[str]
    user_id: Mapped[int] = foreign_id("users")
    user = belongs_to("User")             # utilise user_id (nom de l'attribut + _id)
    tags = belongs_to_many("Tag")         # table pivot post_tag
```

### Identifiant public : `HasUid`

L'identifiant entier finit dans les URL et les réponses (`/orders/1`, `/orders/2`…) : il est énumérable et dévoile le nombre de lignes. `HasUid` ajoute un `uid` aléatoire (UUID v4 en texte, unique) et le met à la place de l'`id` dans les réponses :

```python
from flask_artisan.database import HasUid, Mapped, Model


class Order(Model, HasUid):
    total: Mapped[int]


order = Order.create(total=5)
order.uid                                  # "2268a716-7449-4841-b43b-e29ee3477647"
order.to_dict()                            # {"uid": "2268…", "total": 5, …} : pas d'id
Order.find_by_uid(uid)                     # None si inconnu (ou si ce n'est pas une chaîne)
Order.find_by_uid_or_fail(uid)             # ModelNotFound : 404 pendant une requête
```

```python
Route.get("/orders/<uid>", lambda uid: Order.find_by_uid_or_fail(uid))
```

- La clé entière reste la clé interne : relations, clés étrangères, `Order.find(1)`. Seule la sortie JSON change (`to_dict`, donc la réponse d'un controller).
- Une colonne de clé étrangère vers un autre modèle (`user_id`) reste visible : mettez-la dans `hidden` si elle ne doit pas sortir, et exposez plutôt le `uid` du parent.
- `uid` n'est jamais affectable en masse, même s'il figure dans `fillable` : un client ne choisit pas son identifiant. Ne le modifiez pas non plus à la main, il sert d'adresse.
- La colonne est créée par `flask make:migration` comme les autres (contrainte `uq_<table>_uid`). **Ajouter `HasUid` à un modèle qui a déjà des lignes** : la colonne est obligatoire et unique, la migration générée échouera sur les lignes existantes. Dans la migration, créez la colonne en `nullable=True`, remplissez-la (`str(uuid.uuid4())` pour chaque ligne), puis passez-la à `nullable=False` avec la contrainte d'unicité.

### Modèles en ajout seul : `Immutable`

Pour un journal, un historique ou une preuve : une ligne qui ne doit jamais être modifiée ni supprimée.

```python
from flask_artisan.database import Immutable, Model

class DeliveryOffer(Immutable, Model):
    status: Mapped[str]
    note: Mapped[str | None]
    mutable = ("status",)     # facultatif : les colonnes de suivi qu'on accepte de modifier
```

```python
offer = DeliveryOffer.create(status="pending", note="…")   # créer et lire : normal
offer.update(status="accepted")                              # ok : status est dans mutable
offer.update(note="autre")                                   # ImmutableModelError
offer.delete()                                               # ImmutableModelError, toujours
```

Quatre protections, de la plus proche de l'application à la plus proche des données :

1. `save()` (donc `update()`) lève `ImmutableModelError` sur une ligne déjà en base, sauf si seules des colonnes de `mutable` ont changé. Le changement refusé est annulé en mémoire.
2. `delete()` lève toujours.
3. Des écouteurs SQLAlchemy refusent les mêmes écritures quand elles contournent `save()` : `db.session.delete(offer)`, ou `offer.note = "x"` puis `db.session.commit()`.
4. **Sous PostgreSQL**, un déclencheur refuse aussi le SQL direct, y compris un `UPDATE` ou un `DELETE` en masse (que les écouteurs ne voient pas). `create_all()` le crée tout seul ; dans une migration, ajoutez-le vous-même après la table :

```python
from flask_artisan.database import create_immutable_trigger, drop_immutable_trigger

def upgrade():
    op.create_table("delivery_offers", ...)
    create_immutable_trigger("delivery_offers", mutable=("status",))

def downgrade():
    drop_immutable_trigger("delivery_offers")
    op.drop_table("delivery_offers")
```

`flask make:migration` crée la table mais **n'ajoute pas** le déclencheur : ajoutez l'appel à la main, sinon la table n'est protégée que par le code Python. `create_immutable_trigger` peut être rappelée sans risque (elle remplace le déclencheur).

- Avec `mutable`, `updated_at` est aussi modifiable (le framework la met à jour à chaque `save()`). Sans `mutable`, aucune colonne ne l'est.
- Sous SQLite et MySQL il n'y a pas de déclencheur : seules les protections Python s'appliquent.
- `TRUNCATE`, `DROP TABLE` et `ALTER TABLE` ne sont pas bloqués : la protection vise l'usage courant, pas un administrateur de base. Le déclencheur demande PostgreSQL 10 ou plus.
- Les noms de table et de colonnes passés aux aides doivent être des identifiants simples (lettres, chiffres, `_`), sans schéma qualifié.

## Requêtes

```python
User.create(name="Ana", email="ana@x.io", password=hashed)
User.find(1)
User.find_or_fail(1)                      # 404 pendant une requête
User.where("name", "like", "A%").or_where("email", "like", "%@x.io").order_by("name").get()
User.where_in("id", [1, 2]).count()
User.with_("posts.tags").latest().first() # chargement immédiat des relations
user.update(name="Bob")
user.delete()                             # avec SoftDeletes : deleted_at rempli
User.with_trashed().get()
User.only_trashed().first().restore()
```

- Un controller peut renvoyer un modèle ou une liste de modèles : la réponse est du JSON, sans les champs de `hidden`.
- Avec `fillable`, toute autre clé est ignorée : `User.create(**request.form)` ne prend pas `is_admin` ni `csrf_token`. `id` et les dates ne sont jamais assignables en masse.
- **`save()` valide toute la session.** Si vous modifiez `a` puis appelez `b.save()`, `a` est aussi enregistré. Pour grouper plusieurs écritures :

```python
from flask_artisan import DB

with DB.transaction():      # validé à la sortie, annulé sur exception
    order.save()
    stock.update(quantity=stock.quantity - 1)
```

Un point de sauvegarde (`with DB.session.begin_nested():`) est annulé seul s'il échoue, et avec la transaction qui l'entoure si celle-ci est annulée. SQLite se comporte là comme PostgreSQL et MySQL : le framework ouvre ses transactions avec un `BEGIN` explicite, ce que le pilote `pysqlite` ne fait pas de lui-même. Conséquence : le DDL (migrations comprises) est aussi transactionnel sous SQLite, une migration qui échoue est annulée en entier.

Pour un travail qui ne doit avoir lieu que si la transaction est validée (un envoi de mail, une mise en file), `DB.after_commit` :

```python
with DB.transaction():
    order.save()
    DB.after_commit(lambda: send_receipt(order))   # exécuté après le commit, jamais au rollback
```

Hors transaction, le callback s'exécute tout de suite. Dans un bloc imbriqué, il attend le commit du bloc le plus externe. Une erreur du callback ne remonte pas (la transaction est déjà validée) : elle est écrite dans les logs. Les [notifications](notifications.md#apres-la-validation-de-la-transaction) s'appuient dessus.

`DB.session` donne la session SQLAlchemy, pour tout ce que l'API ne couvre pas.

La session est fermée automatiquement à la fin de chaque requête. Un script ou une commande qui tourne longtemps doit appeler `DB.remove()` quand il a fini, sinon sa connexion reste ouverte.

## Migrations

```bash
flask make:migration "create users"   # compare les modèles à la base, écrit database/migrations/…
flask migrate                         # applique
flask migrate:rollback --step 1       # annule
flask migrate:status                  # [x] appliquée, [ ] en attente
```

Relisez chaque migration générée. Alembic ne voit pas les renommages : il les écrit comme une suppression suivie d'un ajout.

Dans les tests, `DB.create_all()` crée les tables sans passer par les migrations. C'est pratique avec `DB_DATABASE=:memory:`.
