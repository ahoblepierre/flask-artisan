import inspect
import json
import logging
from email.utils import formataddr

from flask_artisan.notifications.base import Notification, ShouldDispatchAfterCommit
from flask_artisan.notifications.models import DatabaseNotification
from flask_artisan.notifications.notifiable import AnonymousNotifiable
from flask_artisan.queue import Job, ShouldQueue
from flask_artisan.queue.serialization import class_path, import_class, serialize

CHANNELS = ("mail", "database")

logger = logging.getLogger(__name__)


def _keep_first(first, exc):
    """La première erreur sera relevée ; les suivantes ne passent pas inaperçues."""
    if first is None:
        return exc
    logger.error("Erreur de notification (une précédente sera relevée)", exc_info=exc)
    return first


def _route_json(value):
    if isinstance(value, tuple) and len(value) == 2:
        address, name = value
        return formataddr((name, address))
    if isinstance(value, list):
        return [_route_json(item) for item in value]
    return value


def _as_list(notifiables) -> list:
    from flask_artisan.database.model import Model
    from flask_artisan.database.query import Builder

    if isinstance(notifiables, Builder):
        return notifiables.get()
    single = (Model, AnonymousNotifiable, str, bytes, dict)
    if isinstance(notifiables, single) or not hasattr(notifiables, "__iter__"):
        return [notifiables]
    return list(notifiables)


class NotificationSender:
    """Le service `"notifications"` : envoie chaque notification sur les canaux de `via()`."""

    def __init__(self, app):
        self._app = app
        # Mode fake : un état du service, vu aussi par ceux qui le tiennent déjà (comme Mail).
        self._faking = False
        self._recorded: list = []
        # Canaux de l'application (push, SMS…) : nom -> classe avec send(notifiable, notification).
        self._custom: dict[str, type] = {}

    def channel(self, name: str, channel_class: type) -> None:
        """Enregistre un canal : `via()` peut renvoyer `name`, `to_<name>()` fournit le contenu."""
        if not isinstance(name, str) or not name.isidentifier() or name in CHANNELS:
            raise ValueError(
                f"Nom de canal invalide : {name!r} (un identifiant Python, "
                f"différent de {', '.join(CHANNELS)})."
            )
        if not inspect.isclass(channel_class) or not callable(getattr(channel_class, "send", None)):
            raise TypeError(
                f"Le canal {name!r} doit être une classe avec une méthode "
                "send(notifiable, notification)."
            )
        self._custom[name] = channel_class

    def known_channels(self) -> tuple[str, ...]:
        return (*CHANNELS, *self._custom)

    def fake(self) -> "NotificationFake":
        """Enregistre les notifications, sans rien envoyer ni mettre en file."""
        self._faking = True
        self._recorded = []
        return NotificationFake(self, self._recorded)

    def restore(self) -> None:
        self._faking = False

    def send(self, notifiables, notification) -> None:
        notifiables = _as_list(notifiables)  # lus maintenant, pas au commit
        if isinstance(notification, ShouldDispatchAfterCommit) and self._app.bound("db"):
            # Dans un DB.transaction() : après le commit, jamais si annulée ; sinon, tout de suite.
            self._app.make("db").after_commit(lambda: self._dispatch(notifiables, notification))
            return
        self._dispatch(notifiables, notification)

    def _dispatch(self, notifiables, notification) -> None:
        if self._faking:
            self._record(notifiables, notification)
            return
        first = None
        queued = isinstance(notification, ShouldQueue)
        # Un destinataire ou un canal en échec n'empêche pas les autres ; la 1re erreur remonte.
        # En file aussi : le pilote sync exécute le job dans push() et propagerait l'erreur.
        for notifiable in notifiables:
            try:
                if not queued:
                    self.send_now(notifiable, notification)
                    continue
                for channel in self.channels(notifiable, notification):
                    try:
                        job = SendQueuedNotification.wrap(notification, notifiable, channel)
                        self._app.make("queue").push(job)
                    except Exception as exc:  # noqa: BLE001 (relevée après les autres envois)
                        first = _keep_first(first, exc)
            except Exception as exc:  # noqa: BLE001 (relevée après les autres envois)
                first = _keep_first(first, exc)
        if first is not None:
            raise first

    def _record(self, notifiables, notification) -> None:
        first = None
        for notifiable in notifiables:  # comme un vrai envoi : un via() en échec n'arrête pas
            try:
                channels = self.channels(notifiable, notification)
                if isinstance(notification, ShouldQueue):
                    # Comme Queue.fake() : une erreur de sérialisation doit se voir sous fake.
                    for channel in channels:
                        serialize(SendQueuedNotification.wrap(notification, notifiable, channel))
                self._recorded.append((notifiable, notification, channels))
            except Exception as exc:  # noqa: BLE001 (relevée après les autres)
                first = _keep_first(first, exc)
        if first is not None:
            raise first

    def channels(self, notifiable, notification) -> list[str]:
        channels = list(notification.via(notifiable))
        known = self.known_channels()
        for channel in channels:
            if channel not in known:
                raise ValueError(
                    f"Canal de notification inconnu : {channel!r} (connus : {', '.join(known)})."
                )
        return channels

    def send_now(self, notifiable, notification, channels=None) -> None:
        if channels is None:
            channels = self.channels(notifiable, notification)
        first = None
        for channel in channels:
            try:
                if channel in self._custom:
                    self._app.make(self._custom[channel]).send(notifiable, notification)
                else:
                    getattr(self, f"_send_{channel}")(notifiable, notification)
            except Exception as exc:  # noqa: BLE001 (relevée après les autres canaux)
                first = _keep_first(first, exc)
        if first is not None:
            raise first

    @staticmethod
    def _payload(notifiable, notification, channel: str):
        method = getattr(notification, f"to_{channel}", None)
        if not callable(method):
            raise NotImplementedError(
                f"{type(notification).__name__} doit définir to_{channel}(notifiable) "
                f"(canal {channel!r} dans via())."
            )
        return method(notifiable)

    def _send_mail(self, notifiable, notification) -> None:
        route = notifiable.route_notification_for("mail")
        if not route:
            logger.warning(
                "%s : aucun destinataire mail pour %r, canal mail ignoré.",
                type(notification).__name__,
                notifiable,
            )
            return
        mailable = self._payload(notifiable, notification, "mail")
        # Toujours synchrone ici : une notification en file l'est déjà par son propre job.
        self._app.make("mail").to(route).send(mailable)

    def _send_database(self, notifiable, notification) -> None:
        if isinstance(notifiable, AnonymousNotifiable):
            raise ValueError(  # noqa: TRY004 (erreur d'usage, pas de type)
                "Canal database impossible pour une notification à la demande "
                "(Notification.route) : aucun destinataire à enregistrer."
            )
        data = self._payload(notifiable, notification, "database")
        name = type(notification).__name__
        if not isinstance(data, dict) or not all(isinstance(k, str) for k in data):
            raise TypeError(f"{name}.to_database() doit renvoyer un dict à clés str.")
        try:
            json.dumps(data, allow_nan=False)  # NaN : refusé par le JSON de Postgres
        except (TypeError, ValueError) as exc:
            raise TypeError(
                f"{type(notification).__name__}.to_database() doit renvoyer du JSON : {exc}"
            ) from None
        DatabaseNotification.create(
            type=class_path(type(notification)),
            notifiable_type=class_path(type(notifiable)),
            notifiable_id=notifiable.id,
            data=data,
        )


class SendQueuedNotification(Job):
    """Job du framework : une notification `ShouldQueue`, pour un destinataire et un canal."""

    @classmethod
    def wrap(cls, notification, notifiable, channel: str) -> "SendQueuedNotification":
        job = cls()
        job.notification_class = class_path(type(notification))
        job.notification_data = {
            k: v for k, v in vars(notification).items() if not k.startswith("_")
        }
        # Un modèle voyage par identifiant (sérialisation de la file) ; à la demande : ses routes.
        if isinstance(notifiable, AnonymousNotifiable):
            # JSON ferait d'un (adresse, nom) une liste, lue comme deux destinataires : formaté.
            job.notifiable = {
                "routes": {ch: _route_json(value) for ch, value in notifiable.routes.items()}
            }
        else:
            job.notifiable = notifiable
        job.channel = channel
        for setting in ("tries", "backoff", "timeout"):
            if hasattr(notification, setting):
                setattr(job, setting, getattr(notification, setting))
        job.on_queue(getattr(notification, "queue", None))
        return job

    def handle(self) -> None:
        from flask_artisan.helpers import app

        sender = app().make("notifications")
        if self.channel not in sender.known_channels():
            raise TypeError(f"Canal invalide dans une notification en file : {self.channel!r}.")
        cls = import_class(self.notification_class, Notification)
        notification = cls.__new__(cls)
        for key, value in (self.notification_data or {}).items():
            if not isinstance(key, str) or key.startswith("_"):
                raise TypeError(f"Attribut invalide dans une notification en file : {key!r}.")
            setattr(notification, key, value)
        notifiable = self.notifiable
        if isinstance(notifiable, dict):
            notifiable = AnonymousNotifiable()
            notifiable.routes = dict(self.notifiable.get("routes") or {})
        # Par son nom : le service partagé (mode fake compris), pas une nouvelle instance.
        sender.send_now(notifiable, notification, [self.channel])


def _same(a, b) -> bool:
    """Même destinataire : même modèle (type et id), ou le même objet à la demande."""
    if isinstance(a, AnonymousNotifiable) or isinstance(b, AnonymousNotifiable):
        return a is b
    return type(a) is type(b) and getattr(a, "id", None) == getattr(b, "id", None)


class NotificationFake:
    """Assertions sur les notifications enregistrées depuis `Notification.fake()`."""

    def __init__(self, sender: NotificationSender, recorded: list):
        self._sender = sender
        self._recorded = recorded

    def restore(self) -> None:
        if self._sender._recorded is self._recorded:  # pas remplacé par un fake() plus récent
            self._sender.restore()

    def __enter__(self) -> "NotificationFake":  # noqa: PYI034 (typing.Self exige 3.11)
        return self

    def __exit__(self, *exc) -> None:
        self.restore()

    def sent(self, notification_class: type) -> list:
        """(destinataire, notification, canaux) des notifications de cette classe."""
        return [r for r in self._recorded if isinstance(r[1], notification_class)]

    def _matching(self, notifiable, notification_class, callback) -> list:
        return [
            r
            for r in self.sent(notification_class)
            if _same(r[0], notifiable) and (callback is None or callback(r[1], r[2]))
        ]

    def assert_sent_to(self, notifiable, notification_class: type, callback=None) -> None:
        if not self._matching(notifiable, notification_class, callback):
            raise AssertionError(
                f"Notification {notification_class.__name__} non envoyée à {notifiable!r}."
            )

    def assert_not_sent_to(self, notifiable, notification_class: type, callback=None) -> None:
        if self._matching(notifiable, notification_class, callback):
            raise AssertionError(
                f"Notification {notification_class.__name__} envoyée à {notifiable!r}."
            )

    def assert_sent_times(self, notification_class: type, times: int) -> None:
        count = len(self.sent(notification_class))
        if count != times:
            raise AssertionError(
                f"Notification {notification_class.__name__} envoyée {count} fois, attendu {times}."
            )

    def assert_nothing_sent(self) -> None:
        if self._recorded:
            names = ", ".join(type(r[1]).__name__ for r in self._recorded)
            raise AssertionError(f"Notifications envoyées : {names}.")

    def assert_sent_on_demand(self, notification_class: type, callback=None) -> None:
        if not [
            r
            for r in self.sent(notification_class)
            if isinstance(r[0], AnonymousNotifiable) and (callback is None or callback(r[1], r[2]))
        ]:
            raise AssertionError(
                f"Notification {notification_class.__name__} non envoyée à la demande."
            )
