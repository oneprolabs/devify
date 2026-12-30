"""Keep old API writers safe across blue/green deploy and image rollback."""

from django.db import migrations


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ("spaces", "0004_desktopbackupconfig_config_revision_and_more"),
    ]

    operations = [
        # Fresh 0004 migrations already keep these defaults. Earlier local
        # installations of 0004 dropped them; repair the SQL schema as well.
        migrations.RunSQL(
            sql="""
                ALTER TABLE spaces_desktopbackupconfig WAIT 5
                ALTER COLUMN config_revision SET DEFAULT 0,
                ALTER COLUMN requires_revision SET DEFAULT 0,
                ALGORITHM=INSTANT, LOCK=NONE
            """,
            reverse_sql=migrations.RunSQL.noop,
        ),
        # Django's old save(update_fields=...) omits all version fields.
        # Protect activated large configurations even if the old API image
        # resumes serving traffic. Ordinary old saves remain possible and
        # invalidate new CAS observations; old receipts supply local revision.
        migrations.RunSQL(
            sql=[
                (
                    """
                CREATE OR REPLACE TRIGGER desktop_backup_legacy_write_guard
                BEFORE UPDATE ON spaces_desktopbackupconfig FOR EACH ROW
                BEGIN
                    IF OLD.requires_revision AND (
                        NEW.config_revision <= OLD.config_revision
                        OR NOT NEW.requires_revision
                    ) THEN
                        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT =
                            'Protected desktop backup configuration requires revision';
                    ELSEIF NEW.config_revision = OLD.config_revision THEN
                        SET NEW.config_revision = OLD.config_revision + 1;
                        SET NEW.last_local_revision = NULL;
                    END IF;
                END
                """,
                    None,
                )
            ],
            reverse_sql=(
                "DROP TRIGGER IF EXISTS desktop_backup_legacy_write_guard"
            ),
        ),
    ]
