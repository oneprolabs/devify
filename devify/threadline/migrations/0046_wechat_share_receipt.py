"""Store a user-scoped idempotency receipt for an explicit share import."""
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("threadline", "0045_imap_sync_receipt"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="WeChatShareReceipt",
            fields=[
                ("id", models.BigAutoField(
                    auto_created=True, primary_key=True,
                    serialize=False, verbose_name="ID",
                )),
                ("fingerprint", models.CharField(max_length=64)),
                ("attachment_count", models.PositiveIntegerField()),
                ("email_message", models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name="wechat_share_receipt",
                    to="threadline.emailmessage",
                )),
                ("user", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    to=settings.AUTH_USER_MODEL,
                )),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("user", "fingerprint"),
                        name="threadline_wechat_share_receipt_key",
                    ),
                ],
            },
        ),
    ]
