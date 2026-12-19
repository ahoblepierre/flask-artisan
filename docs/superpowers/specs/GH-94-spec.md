# GH-94 : un point de sauvegarde n'est pas annulé par le rollback extérieur (SQLite)

Ticket : https://github.com/ahoblepierre/flask-artisan/issues/94

## Pourquoi

Sous SQLite (pilote `pysqlite`), une écriture protégée par un point de sauvegarde (`DB.session.begin_nested()`) n'est pas annulée par le rollback de la transaction qui l'entoure. pysqlite n'ouvre sa transaction qu'au premier `INSERT`/`UPDATE` : un `SAVEPOINT` émis avant tourne hors transaction, sa libération valide l'écriture, et le `rollback()` suivant ne l'annule pas. Reproduit avec les deux formes de SQLite du framework (`:memory:` en connexion partagée, et fichier). PostgreSQL et MySQL se comportent bien ; les tests, qui tournent sur SQLite par défaut, passeraient donc un code faux ou échoueraient à tort selon le moteur.

## Objectif

SQLite se comporte comme les autres moteurs : le rollback extérieur annule les points de sauvegarde libérés, un point de sauvegarde annulé ne défait que lui-même, et le commit garde tout.

## Design

Recette de la documentation de SQLAlchemy pour pysqlite, appliquée à l'engine que crée `DatabaseManager` quand `engine.dialect.driver == "pysqlite"` :

- événement `connect` : `dbapi_connection.isolation_level = None` (le pilote ne gère plus les transactions) ;
- événement `begin` : `BEGIN` explicite émis par SQLAlchemy.

Aucun effet sur PostgreSQL, MySQL ni un autre pilote SQLite.

## Effet de bord assumé

Le DDL devient transactionnel sous SQLite, comme sous PostgreSQL : une migration Alembic qui échoue en cours de route est annulée en entier au lieu de laisser la base à moitié migrée. Les 1262 tests, migrations comprises, passent.

## Hors périmètre

Les SQLite pilotés par un autre driver (aiosqlite…), que le framework ne supporte pas aujourd'hui.

## Tests

`tests/orm/test_manager.py`, pour `:memory:` et un fichier : rollback extérieur annule un point de sauvegarde libéré ; commit le garde ; un point de sauvegarde annulé ne défait que lui ; `session.rollback()` sans bloc `transaction()`.

## Livraison

PR `fix/94-sqlite-savepoint`, `Closes #94`. Doc : `docs/base-de-donnees.md`. CHANGELOG (Corrigé).
