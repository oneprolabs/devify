from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("chat_analysis", "0013_continuous_analysis_tick"),
    ]
    operations = [
        migrations.AlterField(
            model_name="eventsuggestion",
            name="status",
            field=models.CharField(
                choices=[
                    ("pending", "Pending"),
                    ("deferred", "Awaiting the original task"),
                    ("accepted", "Accepted"),
                    ("rejected", "Rejected"),
                ],
                default="pending",
                max_length=20,
            ),
        ),
    ]
