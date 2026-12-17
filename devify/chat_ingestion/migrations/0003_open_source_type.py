from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("chat_ingestion", "0002_uploadbatch_worker_started_at")]

    operations = [
        migrations.AlterField(
            model_name="uploadbatch",
            name="source_type",
            field=models.CharField(max_length=20),
        ),
    ]
