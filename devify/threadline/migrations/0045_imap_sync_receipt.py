"""Persist IMAP synchronization progress without changing existing mail."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("threadline", "0044_index_conversation_tasks")]

    operations = [
        migrations.CreateModel(
            name="IMAPSyncReceipt",
            fields=[
                ("id", models.BigAutoField(auto_created=True,
                    primary_key=True, serialize=False, verbose_name="ID")),
                ("scope", models.CharField(max_length=64)),
                ("uid", models.PositiveBigIntegerField()),
                ("completed", models.BooleanField(default=False)),
                ("message_pk", models.PositiveBigIntegerField(
                    blank=True, null=True)),
                ("delete_pending", models.BooleanField(default=False)),
                ("attempts", models.PositiveIntegerField(default=0)),
                ("retry_at", models.FloatField(default=0)),
                ("mailbox", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    to="threadline.emailmailbox")),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("mailbox", "scope", "uid"),
                        name="threadline_imap_receipt_uid",
                    )
                ],
            },
        ),
    ]
