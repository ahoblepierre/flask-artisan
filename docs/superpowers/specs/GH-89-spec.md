# GH-89 : canaux de notification personnalisés

Ticket : https://github.com/ahoblepierre/flask-artisan/issues/89

## Pourquoi

`NotificationSender.CHANNELS = ("mail", "database")` est une constante : `channels()` refuse tout autre nom et `send_now()` appelle `_send_<canal>`. Un canal (push, SMS) ne peut donc exister que dans le framework. Trouvé en écrivant les notifications push de Bivri.

## Objectif

Une application enregistre un canal, `via()` peut le renvoyer, et il marche en direct, en file et sous `Notification.fake()`. Les pilotes eux-mêmes (FCM, SMS) restent dans les applications.

## Design

```python
Notification.channel("push", PushChannel)   # classe avec send(notifiable, notification)
```

- Le registre vit dans le service `"notifications"` (un par application), pas dans un dictionnaire global : il ne fuit pas d'une application de test à l'autre. `Notification.channel` est une méthode de classe qui lui délègue, comme `send` et `fake`.
- La classe est construite par `app.make` à chaque envoi (autowiring des dépendances). Son `send(notifiable, notification)` lit `notification.to_push(notifiable)` et `notifiable.route_notification_for("push")` (déjà générique : `route_notification_for_push()` sur le modèle).
- `mail` et `database` ne peuvent pas être remplacés ; le nom doit être un identifiant Python (il sert à `to_<canal>`) ; la classe doit avoir une méthode `send`. Sinon `ValueError` / `TypeError` à l'enregistrement.
- Un canal inconnu reste refusé avec le même message, qui liste aussi les canaux enregistrés.
- En file : `SendQueuedNotification.handle` valide le canal contre le service (comme avant, mais canaux enregistrés compris).
- Fake : `channels()` accepte les canaux enregistrés, donc `assert_sent_to` et ses callbacks les voient.

## Hors périmètre

Les pilotes FCM et SMS. L'envoi après validation de transaction (#90).

## Tests

`tests/notifications/test_channels.py` : envoi direct, injection de dépendances, canal inconnu (message), noms refusés, file (sync), fake, job pour un canal non enregistré.

## Livraison

PR `feat/89-canaux`, `Closes #89`. Page `docs/notifications.md` : section « Canaux personnalisés ».
