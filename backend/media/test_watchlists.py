"""The user's own watchlists, and moving the three old ones into them."""
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from .models import MediaItem, Watchlist, WatchlistEntry
from .test_ci1 import lists_of
from .test_m2 import ApiTestCase

DEFAULTS = ["Alone", "With Wife", "Family With Kids"]


class WatchlistApiTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.item = MediaItem.objects.create(imdb_id="tt0000001", title_en="One")

    def post(self, name, status=201):
        response = self.client.post("/api/watchlists/", {"name": name}, format="json")
        self.assertEqual(response.status_code, status, response.content)
        return response.json()

    def test_create_rename_delete(self):
        made = self.post("  Weekend   films ")
        self.assertEqual(made["name"], "Weekend films")
        url = f"/api/watchlists/{made['id']}/"
        self.assertEqual(
            self.client.patch(url, {"name": "Weekend Films"}, format="json").status_code, 200)
        WatchlistEntry.objects.create(media_item=self.item, watchlist_id=made["id"])
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.assertEqual(lists_of(self.item), [])
        self.assertTrue(MediaItem.objects.filter(pk=self.item.pk).exists())

    def test_bad_names(self):
        for name in ["", "  ", "alone", "none", "a;b", "a,b", "x" * 61]:
            self.post(name, 400)

    def test_item_on_several_lists_filter_and_snapshot(self):
        ids = [w.pk for w in Watchlist.objects.all()][:2]
        response = self.client.patch(
            f"/api/media-items/{self.item.pk}/",
            {"watchlist_entries": [{"watchlist": i, "added_at": "2026-03-01"} for i in ids]},
            format="json")
        self.assertEqual(response.status_code, 200, response.content)
        entries = response.json()["watchlist_entries"]
        self.assertEqual([e["watchlist"] for e in entries], [str(i) for i in ids])
        self.assertTrue(entries[0]["added_at"].startswith("2026-03-01"))
        found = self.client.get(f"/api/media-items/?watchlist={ids[1]}").json()
        self.assertEqual(found["count"], 1)
        snap = self.client.get("/api/snapshot/").json()
        self.assertEqual([w["name"] for w in snap["watchlists"]], DEFAULTS)
        self.assertEqual(len(snap["media"][0]["watchlist_entries"]), 2)

    def test_create_item_with_a_list_and_unknown_list(self):
        pk = Watchlist.objects.first().pk
        response = self.client.post("/api/media-items/", {
            "title_en": "Two", "watchlist_entries": [{"watchlist": pk}]}, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(len(response.json()["watchlist_entries"]), 1)
        response = self.client.patch(
            f"/api/media-items/{self.item.pk}/",
            {"watchlist_entries": [{"watchlist": 9999}]}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_import(self):
        def send(cells):
            return self.client.post("/api/bulk-import/", {
                "rows": [{"imdb_id": "tt0000001", **cells}], "mode": "update"},
                format="json").json()

        send({"watchlists": "alone; Halloween"})
        self.assertEqual(lists_of(self.item), ["Alone", "Halloween"])
        send({"watchlist_context": "family_with_kids"})  # an older export
        self.assertEqual(lists_of(self.item), ["Alone", "Family With Kids", "Halloween"])
        send({"watchlists": ""})
        self.assertEqual(len(lists_of(self.item)), 3)
        send({"watchlists": "none"})
        self.assertEqual(lists_of(self.item), [])


class WatchlistMigrationTests(TransactionTestCase):
    old = [("media", "0009_mediafile_subtitles")]
    new = [("media", "0010_watchlists")]

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.migrate(targets)
        executor.loader.build_graph()
        return executor.loader.project_state(targets).apps

    def test_contexts_become_lists_and_back(self):
        apps = self.migrate(self.old)
        self.addCleanup(self.migrate, self.new)
        Item = apps.get_model("media", "MediaItem")
        wife = Item.objects.create(
            imdb_id="tt0000001", title_en="A", watchlist_context="with_wife",
            watchlist_added_at="2026-02-03T10:00:00Z")
        undated = Item.objects.create(
            imdb_id="tt0000002", title_en="B", watchlist_context="alone")
        Item.objects.create(imdb_id="tt0000003", title_en="C")

        apps = self.migrate(self.new)
        Entry = apps.get_model("media", "WatchlistEntry")
        rows = {e.media_item_id: (e.watchlist.name, e.added_at) for e in Entry.objects.all()}
        self.assertEqual(set(rows), {wife.pk, undated.pk})
        self.assertEqual(rows[wife.pk][0], "With Wife")
        self.assertEqual(rows[wife.pk][1].date().isoformat(), "2026-02-03")
        self.assertEqual(rows[undated.pk][0], "Alone")
        names = apps.get_model("media", "Watchlist").objects.values_list("name", flat=True)
        self.assertEqual(sorted(names), sorted(DEFAULTS))

        apps = self.migrate(self.old)
        back = dict(apps.get_model("media", "MediaItem").objects.values_list(
            "imdb_id", "watchlist_context"))
        self.assertEqual(back, {
            "tt0000001": "with_wife", "tt0000002": "alone", "tt0000003": "none"})
