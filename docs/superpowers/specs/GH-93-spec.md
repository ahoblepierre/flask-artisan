# GH-93 : horloge simulée (figer et avancer l'heure)

Ticket : https://github.com/ahoblepierre/flask-artisan/issues/93

## Pourquoi

Aucun moyen de figer ou de décaler l'heure dans les tests (pas d'équivalent de `Carbon::setTestNow` / `travelTo`). Chaque projet écrit son propre module d'horloge et le remplace par `monkeypatch`. Le code du framework qui lit l'heure (jetons, URL signées, cache, limiteur de débit, planificateur) n'en profite pas : on ne peut pas tester une expiration sans attendre. Le framework lui-même a quatre mécanismes différents : `signing._now`, `passwords._now`, `scheduling._now`/`_sleep`, et des tests qui remplacent `time.time` partout.

## Objectif

Une horloge unique, lue par tous les modules du framework, avec une API de test.

## Design

```python
from flask_artisan import Clock

Clock.freeze(datetime(2026, 1, 1, tzinfo=timezone.utc))   # fige ; sans argument : fige maintenant
Clock.travel(minutes=5)                                    # avance (ou recule : valeurs négatives)
Clock.restore()                                            # retour à l'heure réelle

with Clock.freeze(at):        # freeze() et travel() servent aussi de gestionnaire de contexte :
    ...                       # à la sortie, l'état d'AVANT est rétabli (les blocs s'emboîtent)
```

- `Clock.now()` : datetime UTC avec fuseau. `Clock.time()` : secondes Unix (float). `Clock.sleep(s)` : dort pour de vrai si l'heure est réelle ; **si elle est figée, avance l'heure simulée de `s` sans attendre** (sinon une boucle d'attente sur une horloge figée ne finirait jamais, et les tests de `Cache.lock().block()` ou de `schedule:work` seraient lents).
- `freeze(at)` exige un datetime avec fuseau (un datetime naïf est ambigu : `ValueError`) et le convertit en UTC.
- `travel(**delta)` (arguments de `timedelta`) : sur une horloge figée, déplace l'instant figé ; sur une horloge réelle, ajoute un décalage et le temps continue de couler.
- L'état est global au processus (comme `time.time`). `restore()` ou la sortie du `with` le rétablit ; la suite de tests du framework le fait après chaque test, un projet le fait dans sa propre fixture (documenté).
- Implémentation : `Clock.time()` lit `time.time()` et `Clock.sleep` appelle `time.sleep` à chaque appel (pas de copie de la fonction) : un test qui remplace déjà `time.time`/`time.sleep` continue de marcher.

### Modules branchés

Signature des URL (`expires`), limiteur de débit, cache (TTL des pilotes `array` et `file`, attente de `Lock.block`), planificateur (`schedule:run`, `schedule:work`), tokens d'API (expiration #82), réinitialisation de mot de passe, vérification d'e-mail, `created_at`/`updated_at`/`deleted_at` des modèles, `read_at` des notifications.

### Hors périmètre

- **Redis** : l'expiration d'une clé est gérée par le serveur Redis, pas par nous ; `Clock` ne la simule pas (les tests Redis du framework utilisent `fakeredis`, dont l'horloge est la sienne).
- Les cookies de session de Flask (`itsdangerous` lit `time.time` de son côté).
- `uuid7()` (notifications) : il lit `time.time_ns()` pour l'ordre des identifiants ; le figer ferait dépendre l'ordre du seul compteur.
- Un plugin pytest livré avec le framework.

## Tests

`tests/test_clock.py` (API : figer, avancer, restaurer, contexte emboîté, `sleep`, datetime naïf refusé) ; intégration : TTL du cache, attente d'un verrou, limiteur, expiration d'un token, horodatage d'un modèle. Les tests existants qui remplaçaient `signing._now`, `passwords._now`, `scheduling._now`/`_sleep` passent à `Clock`.

## Livraison

PR `feat/93-horloge`, `Closes #93`. Doc : page « Horloge simulée » dans « Tests HTTP » ou à côté ; CHANGELOG (Ajouté).
