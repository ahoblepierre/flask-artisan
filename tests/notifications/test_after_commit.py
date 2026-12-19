import logging

import pytest

from flask_artisan import DB, Queue
from flask_artisan.mail import Mailable
from flask_artisan.notifications import (
    DatabaseNotification,
    Notification,
    ShouldDispatchAfterCommit,
)
from flask_artisan.notifications.sender import SendQueuedNotification
from flask_artisan.queue import ShouldQueue

from .models import NUser


class Paid(Mailable):
    subject = "Payé"


class Saved(Notification, ShouldDispatchAfterCommit):
    def via(self, notifiable):
        return ["database"]

    def to_database(self, notifiable):
        return {}


class Immediate(Notification):
    def via(self, notifiable):
        return ["database"]

    def to_database(self, notifiable):
        return {}


class QueuedSaved(Saved, ShouldQueue):
    pass


class BoomMail(Notification, ShouldDispatchAfterCommit):
    def via(self, notifiable):
        return ["mail"]

    def to_mail(self, notifiable):
        raise RuntimeError("boom")


def rows():
    return DatabaseNotification.query().count()


def test_rollback_sends_nothing(app):
    user = NUser.create(name="A", email="a@x.org")
    with pytest.raises(ValueError), DB.transaction():
        user.notify(Saved())
        raise ValueError
    assert rows() == 0


def test_commit_sends_once_after_the_commit(app):
    user = NUser.create(name="A", email="a@x.org")
    with DB.transaction():
        user.notify(Saved())
        assert rows() == 0  # pas encore
    assert rows() == 1


def test_outside_a_transaction_sends_at_once(app):
    NUser.create(name="A", email="a@x.org").notify(Saved())
    assert rows() == 1


def test_without_the_marker_sends_at_once_even_in_a_transaction(app):
    user = NUser.create(name="A", email="a@x.org")
    with DB.transaction():
        user.notify(Immediate())
        assert rows() == 1


def test_nested_transactions_wait_for_the_outer_commit(app):
    user = NUser.create(name="A", email="a@x.org")
    with DB.transaction():
        with DB.transaction():
            user.notify(Saved())
        assert rows() == 0
    assert rows() == 1


def test_a_rolled_back_notification_does_not_leak_into_the_next_transaction(app):
    user = NUser.create(name="A", email="a@x.org")
    with pytest.raises(ValueError), DB.transaction():
        user.notify(Saved())
        raise ValueError
    with DB.transaction():
        pass
    assert rows() == 0


def test_queue_is_pushed_after_the_commit(app):
    user = NUser.create(name="A", email="a@x.org")
    with Queue.fake() as queue:
        with pytest.raises(ValueError), DB.transaction():
            user.notify(QueuedSaved())
            raise ValueError
        queue.assert_nothing_pushed()
        with DB.transaction():
            user.notify(QueuedSaved())
            queue.assert_nothing_pushed()
        assert len(queue.pushed(SendQueuedNotification)) == 1


def test_fake_records_only_after_the_commit(app):
    user = NUser.create(name="A", email="a@x.org")
    with Notification.fake() as fake:
        with pytest.raises(ValueError), DB.transaction():
            user.notify(Saved())
            raise ValueError
        fake.assert_nothing_sent()
        with DB.transaction():
            user.notify(Saved())
            fake.assert_nothing_sent()
        fake.assert_sent_times(Saved, 1)


def test_recipients_are_read_when_sending_not_at_the_commit(app):
    NUser.create(name="A", email="a@x.org")
    with DB.transaction():
        Notification.send(NUser.query().where("name", "A"), Saved())
        NUser.create(name="A", email="b@x.org")  # arrivé après l'envoi
    assert rows() == 1


def test_a_failing_notification_is_logged_and_does_not_stop_the_others(app, caplog):
    user = NUser.create(name="A", email="a@x.org")
    with caplog.at_level(logging.ERROR, logger="flask_artisan"), DB.transaction():
        user.notify(BoomMail())
        user.notify(Saved())
    # le commit est fait, rien n'est levé, la suivante part
    assert rows() == 1
    assert "boom" in caplog.text


def test_after_commit_runs_at_once_outside_a_transaction(app):
    calls = []
    DB.after_commit(lambda: calls.append(1))
    assert calls == [1]
