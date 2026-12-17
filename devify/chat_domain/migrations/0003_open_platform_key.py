from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("chat_domain", "0002_event_participant_identity")]

    operations = [
        migrations.AlterField(
            model_name="conversation",
            name="platform",
            field=models.CharField(max_length=20),
        ),
    ]
