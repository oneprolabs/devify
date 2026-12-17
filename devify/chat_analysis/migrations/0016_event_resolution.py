from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("chat_analysis", "0015_merge_scheduling_personal_actions"),
    ]

    operations = [
        migrations.AddField(
            model_name="event",
            name="status_resolution",
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="eventsuggestion",
            name="resolution",
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="eventparticipantevidence",
            name="quote",
            field=models.CharField(blank=True, max_length=280, null=True),
        ),
        migrations.AddField(
            model_name="eventparticipantevidence",
            name="assignment_conversation_id",
            field=models.PositiveBigIntegerField(null=True),
        ),
    ]
