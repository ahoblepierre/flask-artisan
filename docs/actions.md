# Actions

Une action est une classe qui porte un cas d'usage : « passer une commande », « annuler un abonnement ». Le controller lit la requête et rend la réponse, l'action fait le travail, et le même code sert aussi à une commande, un job ou un test.

```bash
flask make:action CreateOrder   # app/actions/create_order.py
```

```python
# app/actions/create_order.py
from flask_artisan import Action


class CreateOrder(Action):
    def __init__(self, mailer: Mailer):        # les services sont injectés par le conteneur
        self.mailer = mailer

    def execute(self, user, items):            # les arguments sont ceux de l'appelant
        order = Order.create(user_id=user.id)
        for item in items:
            order.items.append(OrderItem(**item))
        return order
```

```python
order = CreateOrder.run(user, items)
```

`run` construit l'action par le [conteneur](conteneur.md), ouvre une [transaction](base-de-donnees.md), appelle `execute`, valide et renvoie son résultat. Si `execute` lève une exception, tout est annulé et l'exception remonte.

## Actions imbriquées

Une action appelée depuis une autre action, ou depuis un bloc `DB.transaction()`, **rejoint** la transaction en cours : si la dernière échoue, tout est annulé, y compris ce que la première avait déjà écrit.

```python
class Checkout(Action):
    def execute(self, cart):
        order = CreateOrder.run(cart.user, cart.items)
        ChargeCard.run(cart.user, order)        # si ceci lève, la commande est annulée aussi
```

## Sans transaction

```python
class SendNewsletter(Action):
    transactional = False    # pas de transaction (action sans base de données, ou qui gère la sienne)
```

Sans le fournisseur de base de données, `run` n'ouvre aucune transaction non plus.

## Après l'exécution : `after_run`

`after_run(result, *args, **kwargs)` est appelé **dans la transaction**, juste après `execute`. Il est vide par défaut. Une trace d'audit écrite ici est validée avec l'action ou pas du tout, et si `after_run` lève, l'action est annulée :

```python
class AuditedAction(Action):
    def after_run(self, result, *args, **kwargs):
        AuditEntry.create(action=type(self).__name__, actor_id=current_user_id())

class CancelOrder(AuditedAction):
    def execute(self, order): ...
```

Le framework n'impose aucun journal d'audit : la classe de base ci-dessus est à vous.

## Dans un test

```python
def test_create_order(app):
    order = CreateOrder.run(user, [{"sku": "A1", "qty": 2}])
    assert order.items[0].qty == 2
```

Pour remplacer un service, liez-le dans le conteneur avant l'appel : `app.bind(Mailer, FakeMailer)`.

## Limites

- Les paramètres de `execute` ne sont pas injectés par le conteneur : ils viennent de l'appelant. Seul le constructeur reçoit des services.
- `run` n'envoie pas l'action en file. Pour l'exécuter en arrière-plan, appelez `CreateOrder.run(...)` depuis la méthode `handle` d'un [job](queues.md).
