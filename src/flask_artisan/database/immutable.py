"""Déclencheur PostgreSQL des modèles en ajout seul (#91) : SQL, et aides de migration."""

import re

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

# Ni `%` ni `:` dans ce SQL : certains pilotes les liraient comme des paramètres.
FUNCTION = """CREATE OR REPLACE FUNCTION flask_artisan_forbid_change() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  allowed text[] DEFAULT COALESCE(TG_ARGV, CAST(ARRAY[] AS text[]));  -- NULL sans argument
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION USING MESSAGE = 'Table ' || TG_TABLE_NAME || ' en ajout seul, suppression refusée.';
  END IF;
  IF to_jsonb(NEW) - allowed IS DISTINCT FROM to_jsonb(OLD) - allowed THEN
    RAISE EXCEPTION USING MESSAGE = 'Table ' || TG_TABLE_NAME || ' en ajout seul, modification refusée.';
  END IF;
  RETURN NEW;
END;
$$"""


def _identifier(value: str) -> str:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"'{value}' n'est pas un identifiant SQL simple (lettres, chiffres, _).")
    return value


def allowed_columns(mutable=()) -> tuple:
    """Colonnes que le déclencheur laisse changer : la liste blanche, plus `updated_at`."""
    columns = tuple(_identifier(c) for c in mutable)
    return (*columns, "updated_at") if columns else ()


def immutable_trigger_sql(table: str, mutable=()) -> list[str]:
    """Les trois instructions : fonction partagée, suppression de l'ancien déclencheur, création."""
    table = _identifier(table)
    args = ", ".join(f"'{c}'" for c in allowed_columns(mutable))
    return [
        FUNCTION,
        f'DROP TRIGGER IF EXISTS "{table}_immutable" ON "{table}"',
        (
            f'CREATE TRIGGER "{table}_immutable" BEFORE UPDATE OR DELETE ON "{table}" '
            f"FOR EACH ROW EXECUTE FUNCTION flask_artisan_forbid_change({args})"
        ),
    ]


def create_immutable_trigger(table: str, mutable=()) -> None:
    """Dans une migration, après `op.create_table` : refuse UPDATE et DELETE (PostgreSQL)."""
    from alembic import op

    connection = op.get_bind()
    for statement in immutable_trigger_sql(table, mutable):
        connection.exec_driver_sql(statement)


def drop_immutable_trigger(table: str) -> None:
    """Dans une migration, avant de modifier ou supprimer la table."""
    from alembic import op

    table = _identifier(table)
    op.get_bind().exec_driver_sql(f'DROP TRIGGER IF EXISTS "{table}_immutable" ON "{table}"')
