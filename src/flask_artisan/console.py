import importlib
import keyword
import re
import sys
from pathlib import Path
from string import Template

import click
from flask import current_app
from flask.cli import AppGroup, with_appcontext

from flask_artisan.cache import cache_clear, cache_prune
from flask_artisan.queue.commands import COMMANDS as QUEUE_COMMANDS
from flask_artisan.scheduling import COMMANDS as SCHEDULE_COMMANDS

STUBS = Path(__file__).parent / "stubs"


def class_to_file(name: str) -> str:
    """CamelCase → snake_case, sigles compris : HTTPClient → http_client."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", name).lower()


def split_name(name: str, allow_dirs: bool) -> tuple[list[str], str]:
    """ "Admin/UserController" → (["admin"], "UserController")."""
    *dirs, cls = name.split("/")
    if dirs and not allow_dirs:
        raise click.BadParameter(
            f"'{name}' : les sous-dossiers ne sont pas pris en charge ici "
            "(seul le premier niveau du dossier est chargé)."
        )
    for part in [*dirs, cls]:
        # Le nom de fichier (et de fonction pour make:command) ne doit pas être un mot réservé.
        if not part.isidentifier() or any(map(keyword.iskeyword, (part, class_to_file(part)))):
            raise click.BadParameter(
                f"'{name}' : '{part}' ({class_to_file(part)}) n'est pas un nom Python valide."
            )
    if not cls[0].isupper():
        raise click.BadParameter(f"'{name}' : un nom de classe commence par une majuscule.")
    return [class_to_file(d) for d in dirs], cls


def write_stub(
    folder: str, name: str, stub: str, *, force: bool, allow_dirs: bool = True, **values
) -> Path:
    """Écrit `stubs/<stub>.stub` dans `<projet>/<folder>/…/<nom>.py` et renvoie le chemin."""
    dirs, cls = split_name(name, allow_dirs)
    root = current_app.base_path()
    target = root / folder
    for part in dirs:
        shadowed = target / f"{part}.py"
        if shadowed.exists():
            raise click.ClickException(
                f"{shadowed.relative_to(root).as_posix()} existe : un dossier {part}/ le masquerait."
            )
        target = target / part
        target.mkdir(parents=True, exist_ok=True)
        (target / "__init__.py").touch()
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"{class_to_file(cls)}.py"
    relative = path.relative_to(root).as_posix()
    if path.is_dir():
        raise click.ClickException(f"{relative} est un dossier, pas un fichier.")
    if path.exists() and not force:
        raise click.ClickException(f"Le fichier {relative} existe déjà (--force pour l'écraser).")
    source = Template((STUBS / f"{stub}.stub").read_text())
    path.write_text(source.substitute(class_name=cls, **values))
    click.echo(f"Créé : {relative}")
    return path


force_option = click.option("--force", is_flag=True, help="Écrase le fichier s'il existe.")


@click.command("make:controller")
@click.argument("name")
@click.option("--resource", is_flag=True, help="Les 7 méthodes de Route.resource.")
@force_option
@with_appcontext
def make_controller(name, resource, force):
    """Crée un controller dans app/http/controllers."""
    stub = "controller.resource" if resource else "controller"
    write_stub("app/http/controllers", name, stub, force=force)


@click.command("make:request")
@click.argument("name")
@force_option
@with_appcontext
def make_request(name, force):
    """Crée une FormRequest dans app/http/requests."""
    write_stub("app/http/requests", name, "request", force=force)


@click.command("make:event")
@click.argument("name")
@force_option
@with_appcontext
def make_event(name, force):
    """Crée un événement dans app/events."""
    write_stub("app/events", name, "event", force=force)


@click.command("make:listener")
@click.argument("name")
@click.option("--event", "event_name", help="Événement écouté (ex. OrderShipped).")
@force_option
@with_appcontext
def make_listener(name, event_name, force):
    """Crée un écouteur d'événement dans app/listeners."""
    _, cls = split_name(name, allow_dirs=True)
    if event_name is None:
        path = write_stub("app/listeners", name, "listener", force=force)
        lines = [f"  {{VotreÉvénement: [{cls}]}}"]
    else:
        dirs, event_class = split_name(event_name, allow_dirs=True)
        module = ".".join(["app", "events", *dirs, class_to_file(event_class)])
        event_file = Path(*module.split(".")).with_suffix(".py")
        if not current_app.base_path(event_file.as_posix()).is_file():
            raise click.ClickException(
                f"{event_file.as_posix()} introuvable : créez d'abord l'événement "
                f"(flask make:event {event_name})."
            )
        path = write_stub(
            "app/listeners",
            name,
            "listener.event",
            force=force,
            event_import=f"from {module} import {event_class}",
            event_class=event_class,
        )
        lines = [f"  from {module} import {event_class}", f"  {event_class}: [{cls}],"]
    click.echo('Ajoutez-le à "listen" dans app/providers/event_service_provider.py :')
    click.echo("\n".join([f"  {_import_line(path, cls)}", *lines]))


@click.command("make:mail")
@click.argument("name")
@force_option
@with_appcontext
def make_mail(name, force):
    """Crée un mail (Mailable) dans app/mail et son template dans resources/views/emails."""
    dirs, cls = split_name(name, allow_dirs=True)
    view = "/".join(["emails", *dirs, class_to_file(cls)])
    template = current_app.base_path(f"resources/views/{view}.html")
    relative = f"resources/views/{view}.html"
    # Vérifié avant d'écrire la classe : aucun des deux fichiers n'est écrit en cas de refus.
    if template.exists() and not force:
        raise click.ClickException(f"Le fichier {relative} existe déjà (--force pour l'écraser).")
    path = write_stub(
        "app/mail", name, "mail", force=force, view=f"{view}.html", text_view=f"{view}.txt"
    )
    template.parent.mkdir(parents=True, exist_ok=True)
    template.write_text((STUBS / "mail.view.stub").read_text())
    click.echo(f"Créé : {relative}")
    click.echo(
        f"Envoyez-le :\n  {_import_line(path, cls)}\n  from flask_artisan import Mail\n"
        f"  Mail.to(user).send({cls}(...))"
    )


@click.command("make:action")
@click.argument("name")
@force_option
@with_appcontext
def make_action(name, force):
    """Crée une action (un cas d'usage) dans app/actions."""
    path = write_stub("app/actions", name, "action", force=force)
    _, cls = split_name(name, allow_dirs=True)
    click.echo(f"Appelez-la :\n  {_import_line(path, cls)}\n  {cls}.run(...)")


@click.command("make:job")
@click.argument("name")
@force_option
@with_appcontext
def make_job(name, force):
    """Crée un job (file d'attente) dans app/jobs."""
    path = write_stub("app/jobs", name, "job", force=force)
    _, cls = split_name(name, allow_dirs=True)
    click.echo(f"Envoyez-le :\n  {_import_line(path, cls)}\n  {cls}.dispatch(...)")


@click.command("make:notification")
@click.argument("name")
@force_option
@with_appcontext
def make_notification(name, force):
    """Crée une notification (canaux mail, database) dans app/notifications."""
    path = write_stub("app/notifications", name, "notification", force=force)
    _, cls = split_name(name, allow_dirs=True)
    click.echo(f"Envoyez-la :\n  {_import_line(path, cls)}\n  user.notify({cls}(...))")


AUTH_STEPS = """
Reste à faire à la main (projet généré en 0.9 ou plus : layouts/app.html, old(), errors,
User avec Notifiable) :
  1. app/models/user.py : ajoutez MustVerifyEmail avant Model (vérification de l'e-mail)
       from flask_artisan.auth import MustVerifyEmail
       class User(MustVerifyEmail, Authenticatable, HasApiTokens, Notifiable, Model): ...
  2. Facultatif, app/http/kernel.py : alias des middlewares (déjà là dans un projet récent)
       "verified": EnsureEmailIsVerified,  # from flask_artisan.auth
       "signed": ValidateSignature,        # from flask_artisan
     puis .middleware("verified") sur les routes à protéger (ex. /dashboard).
  3. Liens : « S'inscrire » (url_for('register')) dans resources/views/layouts/app.html,
     « Mot de passe oublié ? » (url_for('password.request')) dans resources/views/auth/login.html.
  4. flask make:migration "auth install" puis flask migrate
     (table password_reset_tokens, colonne email_verified_at).
  5. config/mail.py : configurez un vrai transport (le pilote log n'envoie rien).
  6. .env : APP_URL=https://votre-domaine (liens des mails) ; dans un projet généré
     avant la 0.10, ajoutez aussi "url": env("APP_URL") à config/app.py."""


@click.command("auth:install")
@with_appcontext
def auth_install():
    """Installe inscription, mot de passe oublié et vérification de l'e-mail."""
    source = STUBS / "auth"
    root = current_app.base_path()
    files = {
        stub: root / stub.relative_to(source).with_suffix("")
        for stub in sorted(source.rglob("*.stub"))
    }
    existing = [target for target in files.values() if target.exists()]
    if existing:
        # Tout ou rien : on ne modifie jamais un fichier du projet.
        click.echo("Fichiers déjà présents, rien n'a été installé :")
        for target in existing:
            click.echo(f"  {target.relative_to(root).as_posix()}")
        raise click.exceptions.Exit(1)
    for stub, target in files.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(stub.read_text())
        click.echo(f"Créé : {target.relative_to(root).as_posix()}")
    click.echo(AUTH_STEPS)


@click.command("make:model")
@click.argument("name")
@force_option
@with_appcontext
def make_model(name, force):
    """Crée un modèle dans app/models."""
    from flask_artisan.database.model import _table_name

    write_stub("app/models", name, "model", force=force, allow_dirs=False)
    click.echo(f'Ajoutez vos colonnes, puis : flask make:migration "create {_table_name(name)}"')


@click.command("make:middleware")
@click.argument("name")
@force_option
@with_appcontext
def make_middleware(name, force):
    """Crée un middleware dans app/http/middleware."""
    path = write_stub("app/http/middleware", name, "middleware", force=force)
    _, cls = split_name(name, allow_dirs=True)
    click.echo(
        f"Déclarez-le dans app/http/kernel.py :\n  {_import_line(path, cls)}\n"
        f'  middleware = {{"{class_to_file(cls)}": {cls}}}'
    )


@click.command("make:provider")
@click.argument("name")
@force_option
@with_appcontext
def make_provider(name, force):
    """Crée un service provider dans app/providers."""
    path = write_stub("app/providers", name, "provider", force=force)
    _, cls = split_name(name, allow_dirs=True)
    click.echo(f'Ajoutez-le à "providers" dans config/app.py :\n  {_import_line(path, cls)}')


@click.command("make:command")
@click.argument("name")
@click.option("--command", "command_name", help="Nom de la commande (défaut : app:<nom>).")
@force_option
@with_appcontext
def make_command(name, command_name, force):
    """Crée une commande du projet dans app/console/commands."""
    _, cls = split_name(name, allow_dirs=False)
    function = class_to_file(cls)
    command_name = command_name or "app:" + function.replace("_", "-")
    write_stub(
        "app/console/commands",
        name,
        "command",
        force=force,
        allow_dirs=False,
        command=command_name,
        function=function,
    )


@click.command("route:list")
@with_appcontext
def route_list():
    """Liste les routes déclarées avec Route : méthodes, URI, nom, action, middlewares."""
    from flask_artisan.routing import Router

    rows = []
    for route, _endpoint, stack in current_app.make(Router).registered:
        cls, target = route.handler
        action = f"{cls.__name__}@{target}" if cls else target.__name__
        middlewares = ", ".join(
            m.__name__ + (":" + ",".join(params) if params else "") for m, params in stack
        )
        name = route.endpoint_name or ""
        rows.append(("|".join(route.methods), route.rule, name, action, middlewares))
    if not rows:
        click.echo("Aucune route déclarée.")
        return
    rows.sort(key=lambda r: (r[1], r[0]))
    rows.insert(0, ("Méthodes", "URI", "Nom", "Action", "Middlewares"))
    widths = [max(len(r[i]) for r in rows) for i in range(5)]
    for row in rows:
        click.echo("   ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip())


def _import_line(path: Path, cls: str) -> str:
    module = ".".join(path.relative_to(current_app.base_path()).with_suffix("").parts)
    return f"from {module} import {cls}"


COMMANDS = [
    make_controller,
    make_model,
    make_middleware,
    make_provider,
    make_command,
    make_request,
    make_event,
    make_listener,
    make_mail,
    make_action,
    make_job,
    make_notification,
    auth_install,
    route_list,
    *QUEUE_COMMANDS,
    cache_clear,
    cache_prune,
    *SCHEDULE_COMMANDS,
]


class ArtisanGroup(AppGroup):
    """Le groupe `app.cli` : commandes du framework, puis celles de app/console/commands.

    Les commandes du projet ne sont importées que lorsque `flask` en a besoin : un fichier
    cassé ne doit pas empêcher l'app web de démarrer.
    """

    def __init__(self, *args, app, **kwargs):
        super().__init__(*args, **kwargs)
        self._app = app
        self._discovered = False

    def list_commands(self, ctx):
        self._discover()
        return super().list_commands(ctx)

    def get_command(self, ctx, name):
        # Commandes du framework d'abord : un fichier cassé du projet ne bloque pas make:*.
        command = super().get_command(ctx, name)
        if command is None:
            self._discover()
            command = super().get_command(ctx, name)
        return command

    def _discover(self) -> None:
        if self._discovered:
            return
        folder = self._app.app_path("console/commands")
        if not folder.is_dir():
            return
        root = str(self._app.base_path())
        if root not in sys.path:
            sys.path.insert(0, root)
        for file in sorted(folder.glob("*.py")):
            if file.stem == "__init__":
                continue
            try:
                module = importlib.import_module(f"app.console.commands.{file.stem}")
            except Exception as exc:
                raise click.ClickException(
                    f"Erreur dans app/console/commands/{file.name} : {exc}"
                ) from exc
            for value in vars(module).values():
                # Seulement les commandes définies dans ce fichier, pas celles qu'il importe.
                if not isinstance(value, click.Command):
                    continue
                if getattr(value.callback, "__module__", None) != module.__name__:
                    continue
                # Le module reste en cache : une nouvelle app ne doit pas ré-envelopper.
                if not getattr(value.callback, "_artisan_appcontext", False):
                    value.callback = with_appcontext(value.callback)
                    value.callback._artisan_appcontext = True
                self.add_command(value)
        self._discovered = True  # pas avant : une découverte en échec est retentée
