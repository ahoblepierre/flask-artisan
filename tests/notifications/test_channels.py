import pytest

from flask_artisan.notifications import Notification
from flask_artisan.notifications.sender import SendQueuedNotification
from flask_artisan.queue import ShouldQueue

from .models import NUser

SENT: list = []


class Gateway:
    pass


class PushChannel:
    def __init__(self, gateway: Gateway):
        self.gateway = gateway

    def send(self, notifiable, notification):
        SENT.append((notifiable.route_notification_for("push"), notification.to_push(notifiable)))


class Pushed(Notification):
    def via(self, notifiable):
        return ["push"]

    def to_push(self, notifiable):
        return {"title": "Payé"}


class QueuedPushed(Pushed, ShouldQueue):
    pass


def _user():
    user = NUser.create(name="A", email="a@x.org")
    user.route_notification_for_push = lambda: "token-1"
    return user


@pytest.fixture(autouse=True)
def clear_sent():
    SENT.clear()


def test_custom_channel_receives_the_notification(app):
    Notification.channel("push", PushChannel)
    _user().notify(Pushed())
    assert SENT == [("token-1", {"title": "Payé"})]


def test_channel_is_built_by_the_container(app):
    built = []
    app.singleton(Gateway, lambda a: built.append(1) or Gateway())
    Notification.channel("push", PushChannel)
    _user().notify(Pushed())
    assert built == [1]


def test_unknown_channel_lists_registered_ones(app):
    with pytest.raises(ValueError, match=r"'push' \(connus : mail, database\)"):
        _user().notify(Pushed())
    Notification.channel("push", PushChannel)
    Notification.channel("sms", PushChannel)
    with pytest.raises(ValueError, match=r"'fax' \(connus : mail, database, push, sms\)"):
        app.make("notifications").channels(
            _user(), type("F", (Notification,), {"via": lambda s, n: ["fax"]})()
        )


@pytest.mark.parametrize("name", ["mail", "database", "", "my-push", "1push", 3])
def test_register_refuses_bad_names(app, name):
    with pytest.raises(ValueError, match="canal"):
        Notification.channel(name, PushChannel)


def test_register_refuses_a_class_without_send(app):
    with pytest.raises(TypeError, match="send"):
        Notification.channel("push", Gateway)


def test_custom_channel_runs_from_the_queue(app):
    Notification.channel("push", PushChannel)
    _user().notify(QueuedPushed())  # pilote sync : exécuté dans push()
    assert SENT == [("token-1", {"title": "Payé"})]


def test_fake_records_custom_channels(app):
    Notification.channel("push", PushChannel)
    user = _user()
    with Notification.fake() as fake:
        user.notify(Pushed())
    assert SENT == []
    fake.assert_sent_to(user, Pushed, lambda notification, channels: channels == ["push"])


def test_queued_job_for_an_unregistered_channel_fails(app):
    job = SendQueuedNotification.wrap(Pushed(), _user(), "push")
    with pytest.raises(TypeError, match="Canal invalide"):
        job.handle()
