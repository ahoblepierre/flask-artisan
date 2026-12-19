def _sender():
    from flask_artisan.application import Application

    return Application.get_instance().make("notifications")


class ShouldDispatchAfterCommit:
    """Marqueur : envoyée dans un `DB.transaction()`, la notification part après le commit.

    Elle n'existe pas si la transaction est annulée ; hors transaction, l'envoi est immédiat.
    """


class Notification:
    """Une notification : `via()` choisit les canaux, `to_mail()`/`to_database()` les remplissent.

    Pas de façade séparée : `Notification.send(...)`, `.route(...)`, `.fake()` sont des
    méthodes de classe (une façade du même nom se heurterait à cette classe à l'import).
    """

    def via(self, notifiable) -> list[str]:
        raise NotImplementedError(
            f"{type(self).__name__}.via(notifiable) doit renvoyer la liste des canaux."
        )

    @classmethod
    def send(cls, notifiables, notification: "Notification") -> None:
        _sender().send(notifiables, notification)

    @classmethod
    def channel(cls, name: str, channel_class: type) -> None:
        """Enregistre un canal personnalisé : une classe avec `send(notifiable, notification)`."""
        _sender().channel(name, channel_class)

    @classmethod
    def route(cls, channel: str, value):
        from flask_artisan.notifications.notifiable import AnonymousNotifiable

        return AnonymousNotifiable().route(channel, value)

    @classmethod
    def fake(cls):
        return _sender().fake()

    @classmethod
    def restore(cls) -> None:
        _sender().restore()
