import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("chat_analysis", "0012_event_identity_delete_cascades"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.AddField(
            model_name="eventparticipantevidence",
            name="kind",
            field=models.CharField(
                choices=[("action", "Action"), ("follow_up", "Follow-up")],
                db_default="action",
                max_length=10,
            ),
        ),
        migrations.CreateModel(
            name="EventActionOverride",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("reference", models.CharField(max_length=64)),
                ("state", models.CharField(
                    choices=[("open", "Open"), ("done", "Done")],
                    max_length=10,
                )),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("event", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    to="chat_analysis.event",
                )),
                ("user", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    to=settings.AUTH_USER_MODEL,
                )),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("event", "user", "reference"),
                        name="unique_chat_event_action_override",
                    ),
                ],
            },
        ),
    ]
