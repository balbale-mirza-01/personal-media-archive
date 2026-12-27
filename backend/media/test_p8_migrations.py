"""P8 tests: migrations 0004 and 0005 on data that already exists."""
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class UpgradeExistingDatabaseTests(TransactionTestCase):
    before = [("media", "0003_mediaitem_parents_guide_notes")]
    after = [("media", "0005_season_episodes_synced_at")]

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def tearDown(self):
        # leave the test database fully migrated
        self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())
        super().tearDown()

    def test_old_rows_survive_and_blank_genre_ids_become_null(self):
        old = self.migrate(self.before)
        Genre = old.get_model("media", "Genre")
        Item = old.get_model("media", "MediaItem")
        Season = old.get_model("media", "Season")
        Genre.objects.create(name="Drama", imdb_genre_id="in0000076")
        Genre.objects.create(name="Made up", imdb_genre_id="")
        item = Item.objects.create(title_en="Old Show", media_type="series")
        Season.objects.create(media_item=item, season_number=1, title="Season 1")

        new = self.migrate(self.after)
        Genre = new.get_model("media", "Genre")
        Item = new.get_model("media", "MediaItem")
        Season = new.get_model("media", "Season")
        self.assertEqual(Genre.objects.get(name="Drama").imdb_genre_id, "in0000076")
        self.assertIsNone(Genre.objects.get(name="Made up").imdb_genre_id)
        # two genres without an id can now coexist
        Genre.objects.create(name="Another", imdb_genre_id=None)
        item = Item.objects.get(title_en="Old Show")
        self.assertIsNone(item.episodes_total)
        season = Season.objects.get(media_item=item)
        self.assertEqual(season.title, "Season 1")
        self.assertIsNone(season.episodes_synced_at)
