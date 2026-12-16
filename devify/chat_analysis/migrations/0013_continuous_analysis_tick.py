"""Keep the preview migration number without changing configured schedules."""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("chat_analysis", "0012_event_identity_delete_cascades"),
    ]
    operations = []
