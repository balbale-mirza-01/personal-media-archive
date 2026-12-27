"""List or remove genre IMDb ids that older versions of this app invented.

    python manage.py clear_fake_genre_ids            # only list them
    python manage.py clear_fake_genre_ids --apply    # remove them

The genres stay; only the invented id is emptied. A later import from IMDb
fills in the real one.
"""
from django.core.management.base import BaseCommand

from media.ingest import is_invented_genre_id
from media.models import Genre


class Command(BaseCommand):
    help = "List (or, with --apply, remove) invented genre IMDb ids."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Remove the listed ids")

    def handle(self, *args, **opts):
        fake = [g for g in Genre.objects.order_by("name", "pk")
                if is_invented_genre_id(g.imdb_genre_id)]
        if not fake:
            self.stdout.write("No invented genre ids found.")
            return
        for genre in fake:
            self.stdout.write(f"  {genre.name}: {genre.imdb_genre_id}")
        if not opts["apply"]:
            self.stdout.write(f"{len(fake)} invented id(s). Nothing changed; add --apply to remove them.")
            return
        for genre in fake:
            genre.imdb_genre_id = None
            genre.save(update_fields=["imdb_genre_id", "updated_at"])
        self.stdout.write(f"Removed {len(fake)} invented id(s).")
