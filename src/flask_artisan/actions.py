"""Classes d'action : un cas d'usage = une classe, exécutée dans une transaction (#83)."""

from contextlib import nullcontext

from flask_artisan.application import Application


class Action:
    """`CreateOrder.run(user, items)` construit l'action par le conteneur (le constructeur reçoit
    ses services), ouvre une transaction, appelle `execute` puis `after_run`, et valide.
    """

    transactional = True  # False : pas de transaction (action sans base, ou qui gère la sienne)

    def execute(self, *args, **kwargs):
        raise NotImplementedError(f"{type(self).__name__} doit définir execute().")

    def after_run(self, result, *args, **kwargs) -> None:
        """Appelé dans la transaction, après `execute` : une trace d'audit y est atomique."""

    @classmethod
    def run(cls, *args, **kwargs):
        app = Application.get_instance()
        action = app.make(cls)
        db = app.make("db") if cls.transactional and app.bound("db") else None
        with db.transaction() if db else nullcontext():
            result = action.execute(*args, **kwargs)
            action.after_run(result, *args, **kwargs)
        return result
