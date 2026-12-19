# GH-82 et GH-86 : tokens d'API qui expirent et token opaque

Tickets : https://github.com/ahoblepierre/flask-artisan/issues/82 et https://github.com/ahoblepierre/flask-artisan/issues/86

Les deux touchent `auth/tokens.py` et le guard `token` : une seule branche et une seule PR, qui ferme les deux.

## Pourquoi

- **#82** : un token n'a aucune date d'expiration. Volé ou oublié, il reste valide jusqu'à sa suppression manuelle.
- **#86** : le token a la forme `<id>|<secret>` ; l'`id` est le compteur séquentiel de la ligne en base. Ce n'est pas un identifiant de compte, mais il dévoile combien de tokens ont été émis.

## Design

### #86 : token opaque

- `issue_token` renvoie le seul `secret` (`secrets.token_urlsafe(40)`, 54 caractères).
- `find_token` retrouve la ligne par l'**empreinte** SHA-256 du secret (colonne `token`, déjà unique donc indexée), plus par id. L'empreinte d'un secret à forte entropie n'est pas devinable : aucune comparaison à temps constant nécessaire, la base cherche une égalité sur le hash.
- **Compatibilité** : les tokens déjà émis (`<id>|<secret>`) restent valides sans migration, puisque la colonne stocke déjà l'empreinte du seul secret. `find_token` accepte encore ce format : la partie après le dernier `|` est le secret, et la partie avant doit être l'id de la ligne trouvée. Aucun nouveau token n'a ce format.
- Entrée trop longue (plus de 255 caractères) : refusée sans hacher.

### #82 : expiration

- Config `auth.guards.<guard>.expiration`, en **minutes**, depuis la création du token ; absente ou `None` = sans expiration (comportement actuel).
- Pas de colonne ni de migration : l'âge se calcule avec `created_at` à chaque requête. Conséquence voulue : fixer `expiration` s'applique aussi aux tokens déjà émis (un token plus vieux que la durée est refusé dès le déploiement).
- Un token expiré est refusé (401, comme un token inconnu) **et supprimé**.
- Une valeur invalide (pas un nombre, ou ≤ 0, ou booléen) est une erreur du développeur : `AuthenticationError` à la lecture du guard, jamais « sans expiration » en silence.
- `find_token(plain, expiration=None)` ; `TokenGuard` lui passe la valeur de son guard. `last_used_at` ne prolonge pas la durée de vie.

## Hors périmètre

- Expiration par token (colonne `expires_at`) et durée glissante : demandent une migration.
- Horloge simulée dans les tests (#93) : les tests reculent `created_at` en base.

## Tests

`tests/auth/test_tokens.py` : forme du token (plus d'id), recherche par empreinte, ancien format accepté (id correct) ou refusé (id faux), longueur ; expiration (valide, expiré refusé et supprimé, sans config, valeur invalide). `tests/auth/test_middleware.py` : un Bearer expiré donne 401 via `auth:api`.

## Livraison

PR `fix/82-86-tokens`, `Closes #82` et `Closes #86`. Doc `docs/authentification.md` ; CHANGELOG (Sécurité). Release : à décider séparément.
