# GH-83 : classes Action (un cas d'usage = une classe)

Ticket : https://github.com/ahoblepierre/flask-artisan/issues/83

## Pourquoi

Laravel range la logique métier dans des classes d'action ; ici elle finit dans les controllers. Bivri a codé sa propre classe de base (extractible).

## Design

```python
from flask_artisan import Action

class CreateOrder(Action):
    def __init__(self, mailer: Mailer):        # dépendances : autowiring du conteneur
        self.mailer = mailer

    def execute(self, user, items):            # les arguments sont ceux de l'appelant
        ...
        return order

order = CreateOrder.run(user, items)           # point d'entrée
```

- `Action.run(*args, **kwargs)` (méthode de classe) : construit l'action par `app.make(cls)` (donc l'injection du constructeur), ouvre `DB.transaction()`, appelle `execute(*args, **kwargs)` puis `after_run(result, *args, **kwargs)`, valide et renvoie le résultat. Une exception annule tout et remonte.
- Une action appelée depuis une autre, ou depuis un bloc `DB.transaction()`, **rejoint** la transaction courante (comportement de `transaction()`) : l'échec de l'une annule le tout.
- `transactional = False` : pas de transaction (action sans base, ou qui gère la sienne). Sans le fournisseur de base de données (`"db"` non lié), `run` n'ouvre rien non plus.
- `after_run(result, *args, **kwargs)` : point d'extension, vide par défaut, appelé **dans** la transaction (une trace d'audit écrite ici est atomique avec l'action ; si elle lève, l'action est annulée). Pas de mécanisme d'audit dans le framework (#85 reste ouverte) : le projet y met ce qu'il veut, ou le surcharge dans une classe de base maison.
- `execute` non surchargée : `NotImplementedError`.
- `flask make:action CreateOrder` écrit `app/actions/create_order.py` (stub) ; le squelette contient `app/actions/__init__.py`.

## Hors périmètre

- Injection des paramètres de `execute` par le conteneur (les arguments viennent de l'appelant ; le constructeur reçoit les services). Ajoutable plus tard sans casser l'API.
- Exécution en file (un `Job` appelle `Action.run`), événements automatiques, audit (#85).

## Tests

`tests/test_actions.py` : injection du constructeur, arguments, résultat, commit, annulation, imbrication, `transactional = False`, `after_run` dans la transaction, app sans base. `tests/test_console.py` : `make:action`.
