from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("chat_domain", "0003_open_platform_key")]

    operations = [
        migrations.AddIndex(
            model_name="conversation",
            index=models.Index(
                fields=("space", "platform", "source_conversation_id"),
                name="chat_conv_source_lookup",
            ),
        ),
    ]
