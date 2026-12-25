"""Tie the series files already in the database to their episodes (M7).

    python manage.py link_episodes            # only say what would happen
    python manage.py link_episodes --apply    # do it

New files are tied as they are added or linked; this is for the ones linked
before M7. Nothing on the drives is touched and IMDb is not contacted.
Assignments made by hand are left alone.
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from media.episodes import link_series
from media.models import MediaFile, MediaItem


class Command(BaseCommand):
    help = "Show (or, with --apply, make) the links between series files and episodes."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Save the links")

    def handle(self, *args, **opts):
        total = left = 0
        with transaction.atomic():
            series = MediaItem.objects.filter(
                media_type="series", files__isnull=False).distinct()
            for item in series.order_by("title_en", "pk"):
                tied = link_series(item)
                unassigned = MediaFile.objects.filter(media_item=item, episode=None).count()
                if tied or unassigned:
                    self.stdout.write(
                        f"  {item.title_en}: {tied} to tie, {unassigned} unassigned")
                total, left = total + tied, left + unassigned
            if not opts["apply"]:
                transaction.set_rollback(True)
        if opts["apply"]:
            self.stdout.write(f"Tied {total} file(s); {left} unassigned.")
        else:
            self.stdout.write(
                f"{total} file(s) would be tied, {left} left unassigned. "
                "Nothing changed; add --apply to save.")
