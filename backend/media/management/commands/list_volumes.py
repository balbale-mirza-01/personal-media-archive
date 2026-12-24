from django.core.management.base import BaseCommand

from media.volumes import list_volumes


class Command(BaseCommand):
    help = "Show the disk volumes the app can see (compare with `vol E:`)."

    def handle(self, *args, **options):
        found = list_volumes()
        if not found:
            self.stdout.write("No volumes found.")
        for v in found:
            size = f"{v.total_bytes / 1024**3:.0f} GB" if v.total_bytes else "?"
            self.stdout.write(f"{v.root}  serial {v.serial}  {v.kind:9}  {size:>8}  {v.label}")
