from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("media", "0004_genre_optional_id_episodes_total"),
    ]

    operations = [
        migrations.AddField(
            model_name="season",
            name="episodes_synced_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
