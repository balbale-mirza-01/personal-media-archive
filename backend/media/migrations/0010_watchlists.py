"""Three fixed watchlist "contexts" become lists the user can add to.

Each title keeps its list and the date it was added.
"""
import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models

OLD = [("alone", "Alone"), ("with_wife", "With Wife"),
       ("family_with_kids", "Family With Kids")]


def to_lists(apps, schema_editor):
    MediaItem = apps.get_model("media", "MediaItem")
    Watchlist = apps.get_model("media", "Watchlist")
    WatchlistEntry = apps.get_model("media", "WatchlistEntry")
    for context, name in OLD:
        watchlist, _ = Watchlist.objects.get_or_create(name=name)
        items = MediaItem.objects.filter(watchlist_context=context)
        WatchlistEntry.objects.bulk_create([
            WatchlistEntry(watchlist=watchlist, media_item_id=pk, added_at=added or created)
            for pk, added, created in items.values_list("id", "watchlist_added_at", "created_at")
        ])


def to_contexts(apps, schema_editor):
    """Going back, a title keeps one of the three old lists; others are lost."""
    MediaItem = apps.get_model("media", "MediaItem")
    WatchlistEntry = apps.get_model("media", "WatchlistEntry")
    for context, name in reversed(OLD):
        for entry in WatchlistEntry.objects.filter(watchlist__name=name):
            MediaItem.objects.filter(pk=entry.media_item_id).update(
                watchlist_context=context, watchlist_added_at=entry.added_at)


class Migration(migrations.Migration):

    dependencies = [("media", "0009_mediafile_subtitles")]

    operations = [
        migrations.CreateModel(
            name="Watchlist",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=60, unique=True)),
            ],
            options={"ordering": ["id"]},
        ),
        migrations.CreateModel(
            name="WatchlistEntry",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("added_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("media_item", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="watchlist_entries", to="media.mediaitem")),
                ("watchlist", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="entries", to="media.watchlist")),
            ],
            options={"ordering": ["watchlist_id"], "unique_together": {("watchlist", "media_item")}},
        ),
        migrations.RunPython(to_lists, to_contexts),
        migrations.RemoveField(model_name="mediaitem", name="watchlist_context"),
        migrations.RemoveField(model_name="mediaitem", name="watchlist_added_at"),
    ]
