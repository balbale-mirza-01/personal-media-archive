from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from media.models import Genre


class ClearFakeGenreIdsTests(TestCase):
    def setUp(self):
        for name, gid in [("Action", "in0000001"), ("Random", "in4821937"),
                          ("Hashed", "in0456789"), ("None yet", None)]:
            Genre.objects.create(name=name, imdb_genre_id=gid)

    def run_command(self, *args):
        out = StringIO()
        call_command("clear_fake_genre_ids", *args, stdout=out)
        return out.getvalue()

    def ids(self):
        return dict(Genre.objects.values_list("name", "imdb_genre_id"))

    def test_without_apply_only_lists(self):
        before = self.ids()
        out = self.run_command()
        self.assertIn("2 invented id(s). Nothing changed", out)
        self.assertEqual(self.ids(), before)

    def test_apply_clears_only_invented_ids_and_keeps_genres(self):
        self.assertIn("Removed 2", self.run_command("--apply"))
        self.assertEqual(self.ids(), {"Action": "in0000001", "Random": None,
                                      "Hashed": None, "None yet": None})
        self.assertIn("No invented genre ids", self.run_command("--apply"))
