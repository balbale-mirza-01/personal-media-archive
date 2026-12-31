"""Media KArchive data model (PRD §4).

Mirrors the frontend entity shapes so the Phase-7 adapter can map fields
almost 1:1. IDs are exposed as string `id` in the API for frontend parity.
"""
from django.db import models
from django.db.models import Q
from django.utils import timezone


class TimestampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


def keep_scanned_files(collector, field, sub_objs, using):
    """on_delete for MediaFile.media_item.

    A file found by a drive scan (it belongs to a folder) is still on the disk
    after its title is deleted, so its row is kept and only unlinked. A file
    typed in by hand is deleted with the title, as before.
    """
    files = list(sub_objs)
    scanned = [f for f in files if f.folder_id is not None]
    manual = [f for f in files if f.folder_id is None]
    if scanned:
        collector.add_field_update(field, None, scanned)
    if manual:
        models.CASCADE(collector, field, manual, using)


def drop_unlinked_files(collector, field, sub_objs, using):
    """on_delete for MediaFile.hard_drive.

    Files of a title stay (without a drive). Files that belong to no title
    would be unreachable, so they go with the drive.
    """
    files = list(sub_objs)
    linked = [f for f in files if f.media_item_id is not None]
    unlinked = [f for f in files if f.media_item_id is None]
    if linked:
        collector.add_field_update(field, None, linked)
    if unlinked:
        models.CASCADE(collector, field, unlinked, using)


def unlink_folder(collector, field, sub_objs, using):
    """on_delete for MediaFolder.media_item: the folder needs linking again."""
    folders = list(sub_objs)
    if not folders:
        return
    collector.add_field_update(field, None, folders)
    state = field.model._meta.get_field("state")
    matched = [f for f in folders if f.imdb_id]
    new = [f for f in folders if not f.imdb_id]
    if matched:
        collector.add_field_update(state, "matched", matched)
    if new:
        collector.add_field_update(state, "new", new)


class HardDrive(TimestampedModel):
    label = models.CharField(max_length=50, unique=True)  # HDD1, LAPTOP
    name = models.CharField(max_length=200, blank=True)
    mount_path = models.CharField(max_length=500, blank=True)
    is_connected = models.BooleanField(default=False)
    total_size_gb = models.FloatField(null=True, blank=True)
    free_size_gb = models.FloatField(null=True, blank=True)
    # Filled when the drive is registered. The serial identifies the volume
    # even when Windows gives it another letter.
    volume_serial = models.CharField(max_length=64, blank=True)
    volume_label = models.CharField(max_length=100, blank=True)
    # Folder on the volume that holds "Movies" and "Series" ("" = its root).
    library_root = models.CharField(max_length=500, blank=True)
    last_scan_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["volume_serial", "library_root"],
                condition=~Q(volume_serial=""),
                name="media_drive_unique_volume_root",
            )
        ]

    def __str__(self):
        return self.label


class Genre(TimestampedModel):
    GENRE_TYPE_CHOICES = [("main", "Main"), ("sub", "Sub")]

    # Optional: unique when present, NULL when unknown.
    imdb_genre_id = models.CharField(max_length=20, unique=True, null=True, blank=True)
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    genre_type = models.CharField(max_length=10, choices=GENRE_TYPE_CHOICES, default="main")
    parent_genre = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="subgenres"
    )

    def __str__(self):
        return self.name


class Tag(TimestampedModel):
    """Free-form tags (Phase 3/4 addition)."""

    name = models.CharField(max_length=100, unique=True)
    color = models.CharField(max_length=30, default="teal")

    def __str__(self):
        return self.name


class Person(TimestampedModel):
    imdb_person_id = models.CharField(max_length=20, unique=True)  # nm#######
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100, blank=True)
    original_name = models.CharField(max_length=200, blank=True)
    roles = models.JSONField(default=list, blank=True)  # ["director", "actor", ...]
    bio = models.TextField(blank=True)
    profile_image_url = models.URLField(max_length=500, blank=True)
    birth_date = models.DateField(null=True, blank=True)
    death_date = models.DateField(null=True, blank=True)
    nationality = models.CharField(max_length=100, blank=True)

    @property
    def full_name(self):
        """Convenience "First Last" string (frontend renders from parts)."""
        return f"{self.first_name} {self.last_name}".strip()

    def __str__(self):
        return self.full_name


class MediaItem(TimestampedModel):
    MEDIA_TYPE_CHOICES = [("movie", "Movie"), ("series", "Series")]
    WATCH_STATUS_CHOICES = [
        ("unwatched", "Unwatched"),
        ("watching", "Watching"),
        ("watched", "Watched"),
        ("dropped", "Dropped"),
        ("on_hold", "On Hold"),
    ]
    imdb_id = models.CharField(max_length=20, unique=True)  # tt#######
    media_type = models.CharField(max_length=10, choices=MEDIA_TYPE_CHOICES, default="movie")
    title_en = models.CharField(max_length=300)
    title_original = models.CharField(max_length=300, blank=True)
    year = models.IntegerField(null=True, blank=True)
    end_year = models.IntegerField(null=True, blank=True)
    mpa_rating = models.CharField(max_length=20, blank=True)  # PG-13, R...
    runtime_minutes = models.IntegerField(null=True, blank=True)
    aspect_ratio = models.CharField(max_length=20, blank=True)
    languages = models.JSONField(default=list, blank=True)
    countries = models.JSONField(default=list, blank=True)
    synopsis = models.TextField(blank=True)
    poster_url = models.URLField(max_length=500, blank=True)

    genres = models.ManyToManyField(Genre, blank=True, related_name="media_items")
    tags = models.ManyToManyField(Tag, blank=True, related_name="media_items")

    # Credits are stored on the Credit through-model (role: director/creator/actor).
    # Convenience M2M proxies removed to avoid duplicate through-relation errors;
    # access via item.credits.select_related("person").filter(role=...).

    # IMDb metadata
    imdb_rating = models.FloatField(null=True, blank=True)
    imdb_votes = models.IntegerField(null=True, blank=True)
    personal_rating = models.FloatField(null=True, blank=True)
    # Series only: how many episodes IMDb lists, loaded locally or not.
    episodes_total = models.IntegerField(null=True, blank=True)
    # IMDb's own lists, in IMDb's order (the genres relation has no order):
    # {"genres": [name, ...], "interests": [name, ...]}
    imdb_genres = models.JSONField(default=dict, blank=True)
    # When details were last fetched from IMDb (NULL: never or unknown).
    details_fetched_at = models.DateTimeField(null=True, blank=True)

    watch_status = models.CharField(
        max_length=20, choices=WATCH_STATUS_CHOICES, default="unwatched"
    )

    # Parents guide (structured categories + personal notes)
    parents_guide = models.JSONField(default=dict, blank=True)
    parents_guide_notes = models.JSONField(default=dict, blank=True)
    parental_notes = models.TextField(blank=True)

    notes = models.TextField(blank=True)

    def __str__(self):
        return f"{self.title_en} ({self.year})"


class Watchlist(TimestampedModel):
    """A list of titles to watch, named by the user."""

    name = models.CharField(max_length=60, unique=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return self.name


class WatchlistEntry(models.Model):
    watchlist = models.ForeignKey(Watchlist, on_delete=models.CASCADE, related_name="entries")
    media_item = models.ForeignKey(
        MediaItem, on_delete=models.CASCADE, related_name="watchlist_entries")
    added_at = models.DateTimeField(default=timezone.now)

    class Meta:
        unique_together = [("watchlist", "media_item")]
        ordering = ["watchlist_id"]


class Credit(TimestampedModel):
    CREDIT_ROLE_CHOICES = [
        ("director", "Director"),
        ("creator", "Creator"),
        ("writer", "Writer"),
        ("actor", "Actor"),
    ]

    media_item = models.ForeignKey(MediaItem, on_delete=models.CASCADE, related_name="credits")
    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="credits")
    role = models.CharField(max_length=20, choices=CREDIT_ROLE_CHOICES, default="actor")
    character_name = models.CharField(max_length=200, blank=True)
    order = models.IntegerField(default=0)

    class Meta:
        unique_together = [("media_item", "person", "role", "character_name")]
        ordering = ["role", "order"]


class Season(TimestampedModel):
    media_item = models.ForeignKey(MediaItem, on_delete=models.CASCADE, related_name="seasons")
    season_number = models.IntegerField()
    imdb_id = models.CharField(max_length=20, blank=True)
    title = models.CharField(max_length=300, blank=True)
    year = models.IntegerField(null=True, blank=True)
    overview = models.TextField(blank=True)
    poster_url = models.URLField(max_length=500, blank=True)

    # When the episode list was last fetched from IMDb (NULL: never).
    episodes_synced_at = models.DateTimeField(null=True, blank=True)

    # Bottom-up rollups (recomputed whenever episodes change). Episode 0
    # (un-aired, see selectors.UNAIRED_EPISODE) is not counted in them.
    avg_imdb_rating = models.FloatField(null=True, blank=True)
    watched_count = models.IntegerField(default=0)
    episode_count = models.IntegerField(default=0)

    class Meta:
        unique_together = [("media_item", "season_number")]
        ordering = ["season_number"]


class Episode(TimestampedModel):
    WATCH_STATUS_CHOICES = MediaItem.WATCH_STATUS_CHOICES

    season = models.ForeignKey(Season, on_delete=models.CASCADE, related_name="episodes")
    episode_number = models.IntegerField()
    imdb_id = models.CharField(max_length=20, blank=True)
    title = models.CharField(max_length=300, blank=True)
    air_date = models.DateField(null=True, blank=True)
    runtime_minutes = models.IntegerField(null=True, blank=True)
    overview = models.TextField(blank=True)
    still_url = models.URLField(max_length=500, blank=True)
    imdb_rating = models.FloatField(null=True, blank=True)
    imdb_votes = models.IntegerField(null=True, blank=True)
    personal_rating = models.FloatField(null=True, blank=True)
    watch_status = models.CharField(
        max_length=20, choices=WATCH_STATUS_CHOICES, default="unwatched"
    )

    class Meta:
        unique_together = [("season", "episode_number")]
        ordering = ["episode_number"]


class MediaFolder(TimestampedModel):
    """One title folder under a drive's "Movies" or "Series" folder."""

    KIND_CHOICES = [("movie", "Movie"), ("series", "Series")]
    STATE_CHOICES = [
        ("new", "New"),
        ("matched", "Matched"),
        ("review", "Needs review"),
        ("not_found", "Not found"),
        ("linked", "Linked"),
        ("ignored", "Ignored"),
    ]

    drive = models.ForeignKey(HardDrive, on_delete=models.CASCADE, related_name="folders")
    relative_path = models.CharField(max_length=1000)  # from the library root, "/"
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    parsed_title = models.CharField(max_length=300, blank=True)
    parsed_year = models.IntegerField(null=True, blank=True)
    state = models.CharField(max_length=10, choices=STATE_CHOICES, default="new")
    candidates = models.JSONField(default=list, blank=True)
    imdb_id = models.CharField(max_length=20, blank=True)
    last_error = models.TextField(blank=True)
    media_item = models.ForeignKey(
        "MediaItem", null=True, blank=True, on_delete=unlink_folder, related_name="folders"
    )
    present = models.BooleanField(default=True)  # False: gone at the last scan

    class Meta:
        ordering = ["drive_id", "relative_path"]
        constraints = [
            models.UniqueConstraint(
                fields=["drive", "relative_path"], name="media_folder_unique_path")
        ]

    def __str__(self):
        return self.relative_path


class MediaFile(TimestampedModel):
    VERSION_TAG_CHOICES = [
        ("theatrical", "Theatrical"),
        ("extended", "Extended"),
        ("imax", "IMAX"),
        ("remastered", "Remastered"),
        ("other", "Other"),
    ]

    # NULL: found on a drive but not linked to a title yet.
    media_item = models.ForeignKey(
        MediaItem, null=True, blank=True, on_delete=keep_scanned_files, related_name="files"
    )
    hard_drive = models.ForeignKey(
        HardDrive, null=True, blank=True, on_delete=drop_unlinked_files, related_name="files"
    )
    file_path = models.CharField(max_length=1000)
    file_name = models.CharField(max_length=300, blank=True)
    file_size_bytes = models.BigIntegerField(null=True, blank=True)
    quality = models.CharField(max_length=20, blank=True)  # 1080p, 2160p...
    source = models.CharField(max_length=50, blank=True)  # WEB-DL, BluRay...
    codec = models.CharField(max_length=50, blank=True)
    version_tag = models.CharField(
        max_length=20, choices=VERSION_TAG_CHOICES, blank=True, default=""
    )
    is_multi_part = models.BooleanField(default=False)
    part_number = models.IntegerField(null=True, blank=True)
    episode = models.ForeignKey(
        Episode, null=True, blank=True, on_delete=models.SET_NULL, related_name="files"
    )
    # Set by the drive scanner. relative_path starts at the drive's library
    # root; file_path is kept for records added other ways.
    folder = models.ForeignKey(
        MediaFolder, null=True, blank=True, on_delete=models.SET_NULL, related_name="files"
    )
    relative_path = models.CharField(max_length=1000, blank=True)
    season_number = models.PositiveIntegerField(null=True, blank=True)
    episode_number = models.PositiveIntegerField(null=True, blank=True)
    last_episode_number = models.PositiveIntegerField(null=True, blank=True)
    # Set when the user chose (or removed) the episode: nothing redoes it.
    episode_by_hand = models.BooleanField(default=False)
    # Separate subtitle files found beside the video, set by the drive scan:
    # [{"name": "Subs/x.srt", "langs": ["fa"]}].
    subtitle_files = models.JSONField(default=list, blank=True)
    # What the user said, per language: {"fa": true}. A scan never changes it.
    subtitle_ticks = models.JSONField(default=dict, blank=True)
    missing_since = models.DateTimeField(null=True, blank=True)
    # What the user plans to do by hand. The app never moves or deletes the
    # file itself: a later scan sees that it was done and updates the record.
    move_to = models.ForeignKey(
        HardDrive, null=True, blank=True, on_delete=models.SET_NULL, related_name="incoming"
    )
    to_delete = models.BooleanField(default=False)

    class Meta:
        ordering = ["part_number", "file_name"]
        constraints = [
            models.UniqueConstraint(
                fields=["hard_drive", "relative_path"],
                condition=Q(hard_drive__isnull=False) & ~Q(relative_path=""),
                name="media_file_unique_drive_path",
            )
        ]

    def __str__(self):
        return self.file_name or self.file_path


class FileOperation(TimestampedModel):
    """Journal of changes made on a disk, written before each change."""

    KIND_CHOICES = [
        ("rename", "Rename"), ("move", "Move"), ("mkdir", "Create folder"),
        ("rmdir", "Remove empty folder"),
    ]
    STATUS_CHOICES = [
        ("planned", "Planned"), ("done", "Done"), ("failed", "Failed"),
        ("undone", "Undone"),
    ]

    batch_id = models.UUIDField(db_index=True)  # operations confirmed together
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    drive = models.ForeignKey(
        HardDrive, null=True, blank=True, on_delete=models.SET_NULL, related_name="operations")
    drive_label = models.CharField(max_length=50, blank=True)  # kept if the drive goes
    folder = models.ForeignKey(
        MediaFolder, null=True, blank=True, on_delete=models.SET_NULL, related_name="operations")
    source = models.CharField(max_length=1000)
    target = models.CharField(max_length=1000, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="planned")
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.kind} {self.source}"
