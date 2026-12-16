"""Keep old binaries able to delete events and users during rollback."""

from django.db import migrations


def _set_delete_rule(apps, schema_editor, rule):
    connection = schema_editor.connection
    if connection.vendor != "mysql":
        return
    model = apps.get_model("chat_analysis", "EventActionOverride")
    table = model._meta.db_table
    quote = connection.ops.quote_name
    with connection.cursor() as cursor:
        constraints = connection.introspection.get_constraints(cursor, table)
    changes = []
    for name in ("event", "user"):
        field = model._meta.get_field(name)
        (constraint,) = (
            key for key, info in constraints.items()
            if info["columns"] == [field.column] and info["foreign_key"]
        )
        new_name = f"chat_override_{name}_{rule.lower()}"
        if constraint == new_name:
            continue
        target = field.target_field
        changes.extend((
            f"DROP FOREIGN KEY {quote(constraint)}",
            f"ADD CONSTRAINT {quote(new_name)} "
            f"FOREIGN KEY ({quote(field.column)}) "
            f"REFERENCES {quote(target.model._meta.db_table)} "
            f"({quote(target.column)}) ON DELETE {rule}",
        ))
    if changes:
        schema_editor.execute(
            f"ALTER TABLE {quote(table)} " + ", ".join(changes)
        )


def forwards(apps, schema_editor):
    _set_delete_rule(apps, schema_editor, "CASCADE")


def backwards(apps, schema_editor):
    _set_delete_rule(apps, schema_editor, "RESTRICT")


class Migration(migrations.Migration):
    atomic = False
    # MariaDB creates the initial foreign keys after CreateModel exits.
    dependencies = [("chat_analysis", "0013_event_personal_actions")]
    operations = [migrations.RunPython(forwards, backwards)]
