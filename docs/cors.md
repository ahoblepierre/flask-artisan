# CORS

Une application front servie depuis un autre domaine (une SPA sur `https://app.example.com` qui appelle l'API sur `https://api.example.com`) n'est autorisée par le navigateur que si l'API répond avec les bons en-têtes CORS, y compris à la requête préliminaire `OPTIONS` qu'il envoie avant un `POST` ou une requête avec en-tête `Authorization`.

Flask-Artisan n'embarque pas de CORS : Flask reste le moteur, et l'extension [Flask-CORS](https://flask-cors.readthedocs.io/) fonctionne telle quelle sur les routes `Route.*`.

## Installation

```bash
pip install flask-cors
```

## Branchement

Dans le `boot()` d'un provider (le squelette prévoit `AppServiceProvider.boot()` pour les extensions Flask) :

```python
from flask_cors import CORS

from flask_artisan import ServiceProvider


class AppServiceProvider(ServiceProvider):
    def boot(self):
        CORS(
            self.app,
            origins=["https://app.example.com"],   # origines exactes, jamais "*"
            resources={r"/api/*": {}},              # seulement les routes d'API
            allow_headers=["Authorization", "Content-Type"],
            max_age=600,                            # le navigateur garde la réponse préliminaire 10 min
        )
```

Les requêtes préliminaires `OPTIONS` sont traitées par Flask-CORS pour chaque route déclarée avec `Route.get`, `Route.post`… : inutile de déclarer une route `OPTIONS`.

## À savoir

- **Origines exactes.** Listez chaque origine (schéma, domaine et port). `"*"` autorise tous les sites ; ne l'utilisez jamais avec `supports_credentials=True`.
- **Token ou cookies.** Avec un token `Authorization: Bearer …` (guard `api`), aucun cookie ne circule : laissez `supports_credentials` à `False`. Ne l'activez que si le front doit envoyer les cookies de session, et alors seulement avec des origines exactes.
- **Limitez les chemins.** `resources={r"/api/*": {}}` laisse les pages web (`routes/web.py`) hors CORS.
- **Une origine refusée** reçoit une réponse sans en-tête `Access-Control-Allow-Origin` : le navigateur bloque l'appel, le serveur ne renvoie pas d'erreur.
