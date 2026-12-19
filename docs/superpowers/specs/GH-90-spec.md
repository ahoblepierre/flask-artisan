# GH-90 : envoyer une notification après la validation de la transaction

Ticket : https://github.com/ahoblepierre/flask-artisan/issues/90

## Pourquoi

`NotificationSender.send()` envoie tout de suite (ou pousse le job tout de suite). Dans un `DB.transaction()` :

- un mail ou un push peut annoncer un événement qui n'a jamais eu lieu, si la transaction est annulée ;
- un envoi lent (HTTP) se fait pendant que les verrous de ligne sont tenus ;
- avec une file, le worker peut lire la base avant le commit et ne pas voir la ligne.

Laravel traite ce cas avec `ShouldDispatchAfterCommit`.

## Objectif

Une notification marquée `ShouldDispatchAfterCommit`, envoyée pendant un `DB.transaction()`, part (ou est mise en file) **après** le commit, et n'existe pas si la transaction est annulée. Hors transaction : envoi immédiat, comme avant.

## Design

```python
class InvoicePaid(Notification, ShouldDispatchAfterCommit): ...
```

- `DatabaseManager.after_commit(callback)` : dans un `transaction()`, enregistre le callback ; hors transaction, l'appelle tout de suite. `transaction()` exécute les callbacks de la transaction **la plus externe** une fois le commit fait et la transaction fermée, dans l'ordre d'enregistrement, et les jette au rollback (exception du bloc, ou échec du commit). Un bloc imbriqué rejoint le bloc courant : ses callbacks attendent le commit externe.
- `NotificationSender.send()` : pour une notification `ShouldDispatchAfterCommit` et une base disponible (`"db"` lié), le travail entier (envoi, mise en file, **enregistrement sous `Notification.fake()`**) passe par `after_commit`. Les destinataires (un `Builder` y compris) sont évalués à l'appel, pas au commit.
- Une erreur dans un callback **ne remonte pas** : le commit est fait, lever ferait croire à l'appelant que la transaction a échoué. Elle est écrite dans les logs (`flask_artisan.database.manager`), et les callbacks suivants s'exécutent.
- Une notification sans le marqueur garde l'envoi immédiat, transaction ou non.

## Hors périmètre

- Événements et jobs (`Queue.push`) : même besoin, hors de ce ticket (le marqueur est dans `flask_artisan.notifications`, à déplacer le jour où un second service l'utilise).
- Les sessions SQLAlchemy utilisées sans `DB.transaction()` (écouteurs `after_commit` à la main) : seule la transaction du framework est suivie.
- Une option `after_commit=True` par appel : le marqueur sur la classe suffit pour ce ticket.

## Tests

`tests/notifications/test_after_commit.py` (dont `DB.after_commit` hors transaction) : rollback, commit (rien avant, un seul envoi après), hors transaction, imbriqué, sans marqueur, file, fake, callback en échec, pas de fuite entre transactions.

## Livraison

PR `feat/90-apres-commit`, `Closes #90`. Doc : `docs/notifications.md` (section « Après la validation de la transaction ») et `docs/base-de-donnees.md` (`after_commit`).
