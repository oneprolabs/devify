from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("chat_sources", "0001_initial")]

    operations = [
        migrations.AlterField(
            model_name="source",
            name="channel_type",
            field=models.CharField(max_length=20),
        ),
    ]
