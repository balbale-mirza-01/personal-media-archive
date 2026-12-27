"""DRF viewsets & API views for Media KArchive."""
import re
import uuid
from datetime import date

from django.contrib.auth import authenticate
from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.authtoken.models import Token
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from . import drives, episodes, fetch_queue, library_scan, match_queue, rename, subtitles, volumes
from .bulk_match import bulk_match_lines
from .episodes import link_series
from .imdb import adapter
from .imdb_client import get_title_details, search_titles
from .ingest import ingest_selections
from .models import (
    Episode, FileOperation, Genre, HardDrive, MediaFile, MediaFolder, MediaItem, Person, Season, Tag,
)
from .permissions import IsLocalRequest
from .scanner import scan_directory
from .selectors import UNAIRED_EPISODE, recompute_season, recompute_series
from .serializers import (
    BulkImportSerializer,
    GenreSerializer,
    HardDriveSerializer,
    MediaFileSerializer,
    MediaItemSerializer,
    PersonSerializer,
    SeasonSerializer,
    TagSerializer,
)


@api_view(["GET"])
@permission_classes([AllowAny])
def health(request):
    """Unauthenticated liveness probe used by the frontend to decide
    whether to run in API mode or fall back to the local demo store."""
    from django.db import connection
    try:
        connection.ensure_connection()
        db = True
    except Exception:
        db = False
    return Response({"status": "ok", "db": db, "items": MediaItem.objects.count() if db else 0})


@api_view(["POST"])
@permission_classes([AllowAny])
def obtain_token(request):
    """Demo-login compatible endpoint: POST {username, password} -> {token}."""
    user = authenticate(
        request, username=request.data.get("username"), password=request.data.get("password")
    )
    if user is None:
        return Response({"detail": "Invalid credentials"}, status=status.HTTP_401_UNAUTHORIZED)
    token, _ = Token.objects.get_or_create(user=user)
    return Response({"token": token.key, "username": user.username})


class HardDriveViewSet(viewsets.ModelViewSet):
    queryset = HardDrive.objects.all()
    serializer_class = HardDriveSerializer
    permission_classes = [IsAuthenticated]
    search_fields = ["label", "name"]

    LOCAL = [IsAuthenticated, IsLocalRequest]

    @action(detail=False, methods=["get"], permission_classes=LOCAL)
    def volumes(self, request):
        """Disks connected now, with the drives registered on each."""
        registered = {}
        for drive in HardDrive.objects.exclude(volume_serial=""):
            registered.setdefault(drive.volume_serial, []).append(drive.label)
        return Response([
            {"serial": v.serial, "root": v.root, "label": v.label, "kind": v.kind,
             "total_size_gb": round(v.total_bytes / drives.BYTES_PER_GB, 2)
             if v.total_bytes else None,
             "drives": registered.get(v.serial, [])}
            for v in volumes.list_volumes()
        ])

    @action(detail=False, methods=["get"], permission_classes=LOCAL)
    def browse(self, request):
        """Folders of a volume, to pick the library folder."""
        try:
            return Response(drives.browse(
                request.query_params.get("serial", ""),
                request.query_params.get("path", "")))
        except drives.DriveError as exc:
            return _bad_request(str(exc))

    @action(detail=False, methods=["post"], permission_classes=LOCAL)
    def register(self, request):
        """A new drive: {label, name, volume_serial, library_root}."""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self._bind(HardDrive(**serializer.validated_data), request, 201)

    @action(detail=True, methods=["post"], permission_classes=LOCAL)
    def bind(self, request, pk=None):
        """Set or change the folder of an existing drive."""
        return self._bind(self.get_object(), request, 200)

    def _bind(self, drive, request, ok_status):
        try:
            drives.bind(drive, str(request.data.get("volume_serial") or ""),
                        request.data.get("library_root", ""))
        except drives.DriveError as exc:
            return _bad_request(str(exc))
        return Response(self.get_serializer(drive).data, status=ok_status)

    @action(detail=True, methods=["post"], permission_classes=LOCAL)
    def scan(self, request, pk=None):
        """What is in the drive's Movies and Series folders. Adds nothing."""
        try:
            return Response(library_scan.scan(self.get_object()))
        except drives.DriveError as exc:
            return _bad_request(str(exc))

    @action(detail=True, methods=["post"], permission_classes=LOCAL)
    def add(self, request, pk=None):
        """Store the ticked folders: {"paths": ["Movies/Folder", ...]}."""
        paths = request.data.get("paths")
        if not isinstance(paths, list) or not paths:
            return _bad_request("Tick at least one folder.")
        try:
            return Response(library_scan.add(self.get_object(), paths))
        except drives.DriveError as exc:
            return _bad_request(str(exc))

    @action(detail=False, methods=["post"], permission_classes=LOCAL)
    def refresh(self, request):
        """Check which drives are connected and return them all."""
        drives.refresh()
        return Response(self.get_serializer(HardDrive.objects.order_by("id"), many=True).data)


def _queue_row(folder, known):
    files = list(folder.files.all())
    item = folder.media_item
    return {
        "id": folder.id,
        "drive": str(folder.drive_id),
        "drive_label": folder.drive.label,
        "path": folder.relative_path,
        "name": folder.relative_path.rsplit("/", 1)[-1],
        "kind": folder.kind,
        "title": folder.parsed_title,
        "year": folder.parsed_year,
        "state": folder.state,
        "present": folder.present,
        "imdb_id": folder.imdb_id,
        "last_error": folder.last_error,
        "linked_id": str(item.id) if item else "",
        "linked_title": item.title_en if item else "",
        "linked_type": item.media_type if item else "",
        "file_count": len(files),
        "sample_file": min((f.file_name for f in files), key=str.casefold, default=""),
        "candidates": [{**c, "in_library": c["imdb_id"] in known} for c in folder.candidates],
    }


class MatchQueueViewSet(viewsets.ViewSet):
    """Scanned folders and their IMDb match. Uses the database and IMDb's
    search only, never the disk."""

    permission_classes = [IsAuthenticated]

    def _rows(self, folders):
        known = set(MediaItem.objects.values_list("imdb_id", flat=True))
        folders = folders.select_related("drive", "media_item").prefetch_related("files")
        return [_queue_row(f, known) for f in folders]

    def _drive(self, value):
        return int(value) if str(value or "").isdecimal() else None

    def list(self, request):
        waiting = match_queue.pending().values_list("pk", flat=True)
        folders = self._rows(MediaFolder.objects.order_by("drive_id", "relative_path"))
        waiting = set(waiting)
        fetchable = set(fetch_queue.pending().values_list("pk", flat=True))
        return Response({"folders": [
            {**f, "pending": f["id"] in waiting, "fetchable": f["id"] in fetchable}
            for f in folders]})

    def _flagged(self, ids):
        """Rows of the folders a request changed, with their queue flags."""
        folders = MediaFolder.objects.filter(pk__in=ids)
        waiting = set(match_queue.pending().filter(pk__in=ids).values_list("pk", flat=True))
        fetchable = set(fetch_queue.pending().filter(pk__in=ids).values_list("pk", flat=True))
        return [{**f, "pending": f["id"] in waiting, "fetchable": f["id"] in fetchable}
                for f in self._rows(folders)]

    @action(detail=False, methods=["post"])
    def step(self, request):
        """Match the next few folders: {"after": cursor, "drive": id or ""}."""
        after = self._drive(request.data.get("after")) or 0
        result = match_queue.step(after, self._drive(request.data.get("drive")))
        return Response({**result, "folders": self._flagged(result["done"])})

    @action(detail=False, methods=["post"], url_path="fetch-next")
    def fetch_next(self, request):
        """Fetch the next queued title: {"after": cursor, "drive": id or ""}."""
        after = self._drive(request.data.get("after")) or 0
        result = fetch_queue.step(after, self._drive(request.data.get("drive")))
        return Response({**result, "folders": self._flagged(result["done"])})

    @action(detail=True, methods=["post"])
    def fetch(self, request, pk=None):
        """Fetch this folder's title, or refresh it when already linked."""
        folder = MediaFolder.objects.filter(pk=self._drive(pk)).first()
        if folder is None:
            return Response({"detail": "That folder is gone."}, status=404)
        try:
            result = fetch_queue.fetch_folder(folder)
        except match_queue.MatchError as exc:
            return _bad_request(str(exc))
        return Response({**result, "folders": self._flagged(result["done"])})

    @action(detail=True, methods=["post"])
    def unlink(self, request, pk=None):
        return self._change(pk, fetch_queue.unlink)

    def _change(self, pk, change):
        folder = MediaFolder.objects.filter(pk=self._drive(pk)).first()
        if folder is None:
            return Response({"detail": "That folder is gone."}, status=404)
        try:
            change(folder)
        except match_queue.MatchError as exc:
            return _bad_request(str(exc))
        return Response(self._flagged([folder.pk])[0])

    @action(detail=True, methods=["post"])
    def match(self, request, pk=None):
        return self._change(pk, lambda f: match_queue.set_id(f, request.data.get("imdb_id")))

    @action(detail=True, methods=["post"])
    def ignore(self, request, pk=None):
        return self._change(pk, match_queue.ignore)

    @action(detail=True, methods=["post"])
    def reset(self, request, pk=None):
        return self._change(pk, match_queue.reset)


class GenreViewSet(viewsets.ModelViewSet):
    queryset = Genre.objects.select_related("parent_genre").all()
    serializer_class = GenreSerializer
    permission_classes = [IsAuthenticated]
    search_fields = ["name", "imdb_genre_id"]

    def get_queryset(self):
        qs = super().get_queryset()
        gt = self.request.query_params.get("genre_type")
        parent = self.request.query_params.get("parent")
        if gt:
            qs = qs.filter(genre_type=gt)
        if parent:
            qs = qs.filter(parent_genre_id=parent)
        return qs


class TagViewSet(viewsets.ModelViewSet):
    queryset = Tag.objects.all()
    serializer_class = TagSerializer
    permission_classes = [IsAuthenticated]
    search_fields = ["name"]


class PersonViewSet(viewsets.ModelViewSet):
    queryset = Person.objects.all()
    serializer_class = PersonSerializer
    permission_classes = [IsAuthenticated]
    search_fields = ["first_name", "last_name", "imdb_person_id"]

    @action(detail=True, methods=["get"])
    def filmography(self, request, pk=None):
        person = self.get_object()
        items = MediaItem.objects.filter(credits__person=person).distinct()
        return Response(MediaItemSerializer(items, many=True).data)


def _series_summary(item):
    return {
        "id": str(item.id),
        "watch_status": item.watch_status,
        "imdb_rating": item.imdb_rating,
        "episodes_total": item.episodes_total,
    }


def _is_placeholder_title(title):
    title = (title or "").strip()
    return not title or re.fullmatch(r"episode\s+\d+", title, re.IGNORECASE) is not None


def _merge_episodes(season, fetched, warnings):
    """Upsert IMDb's episodes into ``season`` by episode number.

    Always refreshes the IMDb rating and votes (when IMDb gives a value).
    Fills the id, air date and title only when empty, or when the title is
    the placeholder "Episode N". Never touches watch status, personal rating
    or files, and never removes an episode. Returns (created, updated).
    """
    local = {e.episode_number: e for e in season.episodes.all()}
    seen, created, updated = set(), 0, 0
    for row in fetched:
        number = row["number"]
        if number is None:
            warnings.append(f"Skipped an episode without a number: {row['title']!r}")
            continue
        if number in seen:
            warnings.append(f"Episode {number} is listed twice; the first one was used")
            continue
        seen.add(number)

        episode = local.get(number)
        if episode is None:
            Episode.objects.create(
                season=season, episode_number=number, imdb_id=row["id"] or "",
                title=row["title"] or "", air_date=_air_date(row["release_date"]),
                imdb_rating=row["rating"], imdb_votes=row["votes"])
            created += 1
            continue

        changed = []
        for name, value in (("imdb_rating", row["rating"]), ("imdb_votes", row["votes"])):
            if value is not None and getattr(episode, name) != value:
                setattr(episode, name, value)
                changed.append(name)
        if not episode.imdb_id and row["id"]:
            episode.imdb_id = row["id"]
            changed.append("imdb_id")
        if episode.air_date is None and _air_date(row["release_date"]):
            episode.air_date = _air_date(row["release_date"])
            changed.append("air_date")
        if row["title"] and _is_placeholder_title(episode.title) \
                and episode.title != row["title"]:
            episode.title = row["title"]
            changed.append("title")
        if changed:
            episode.save(update_fields=changed + ["updated_at"])
            updated += 1

    missing = sorted(set(local) - seen)
    if missing:
        warnings.append(
            "Not on IMDb, kept as they are: episode "
            + ", ".join(str(n) for n in missing))
    return created, updated


def _fill_season_year(season):
    """IMDb pages give no season year: use the earliest episode air date."""
    if season.year:
        return
    first = season.episodes.exclude(air_date=None).order_by("air_date").first()
    if first:
        season.year = first.air_date.year
        season.save(update_fields=["year", "updated_at"])


def _air_date(text):
    """IMDb gives YYYY, YYYY-MM or YYYY-MM-DD; only a full date fits a DateField."""
    try:
        return date.fromisoformat(text) if text else None
    except ValueError:
        return None


class SeasonViewSet(viewsets.ModelViewSet):
    queryset = Season.objects.select_related("media_item").prefetch_related("episodes").all()
    serializer_class = SeasonSerializer
    permission_classes = [IsAuthenticated]

    def perform_destroy(self, instance):
        item = instance.media_item
        super().perform_destroy(instance)
        recompute_series(item)

    @action(detail=True, methods=["post"], url_path="fetch-episodes")
    def fetch_episodes(self, request, pk=None):
        """Load this season's episode list from IMDb (one request).

        Episodes are matched by number: existing ones keep their watch status,
        personal rating and files; new ones are added. See ``_merge_episodes``.
        """
        season = self.get_object()
        item = season.media_item
        if item.media_type != "series":
            return _bad_request("Only series have seasons")
        try:
            fetched = adapter.scrape_season_episodes(item.imdb_id, season.season_number)
        except adapter.ImdbScrapeError as exc:
            return _imdb_error(exc)

        warnings = list(fetched["warnings"])
        with transaction.atomic():
            created, updated = _merge_episodes(season, fetched["episodes"], warnings)
            if fetched["episodes"]:
                season.episodes_synced_at = timezone.now()
                season.save(update_fields=["episodes_synced_at", "updated_at"])
            else:
                warnings.append(
                    f"IMDb listed no episodes for season {season.season_number}; "
                    "it is not marked as loaded")
            _fill_season_year(season)
            link_series(item)
            recompute_season(season)
            # New episodes start unwatched: only derive the series status when
            # something is watched, so a status set by hand is not reset.
            recompute_series(item, derive_status=any(
                s.watched_count for s in item.seasons.all()))

        item.refresh_from_db()
        season = Season.objects.prefetch_related("episodes").get(pk=season.pk)
        return Response({
            "season": SeasonSerializer(season).data,
            "series": _series_summary(item),
            "files": MediaFileSerializer(item.files.all(), many=True).data,
            "created": created,
            "updated": updated,
            "warnings": warnings,
        })


class EpisodeActionMixin:
    """Extra write actions used by the SeriesTree accordion UI."""


class MediaItemViewSet(viewsets.ModelViewSet):
    queryset = MediaItem.objects.prefetch_related(
        "genres", "tags", "credits__person", "files", "seasons__episodes"
    ).all()
    serializer_class = MediaItemSerializer
    permission_classes = [IsAuthenticated]

    def get_serializer(self, *args, **kwargs):
        # Accept the frontend's nested write payloads (cast/crew) under the
        # canonical `credit_payloads` key.
        data = kwargs.get("data")
        if data is None and len(args) > 1:
            data = args[1]
        try:
            has_credits = "credits" in data
        except TypeError:
            has_credits = False
        if has_credits and "credit_payloads" not in data:
            mutable = dict(data)
            raw = mutable.pop("credits")
            if isinstance(raw, list):
                mutable["credit_payloads"] = [
                    {
                        "person": c.get("person_id") or c.get("person"),
                        "role": c.get("role_type") or c.get("role") or "actor",
                        "character_name": c.get("character_name")
                        or (c.get("role") if c.get("role_type") == "actor" else ""),
                        "order": c.get("order", i),
                    }
                    for i, c in enumerate(raw)
                    if isinstance(c, dict)
                ]
            kwargs["data"] = mutable
        return super().get_serializer(*args, **kwargs)

    def get_queryset(self):
        qs = super().get_queryset()
        p = self.request.query_params
        if p.get("search"):
            q = p["search"]
            from django.db.models import Q

            qs = qs.filter(Q(title_en__icontains=q) | Q(title_original__icontains=q) | Q(imdb_id=q))
        for field in ("media_type", "watch_status", "watchlist_context", "mpa_rating"):
            if p.get(field):
                qs = qs.filter(**{field: p[field]})
        if p.get("genre"):
            qs = qs.filter(genres__id=p["genre"]).distinct()
        if p.get("tag"):
            qs = qs.filter(tags__id=p["tag"]).distinct()
        if p.get("person"):
            qs = qs.filter(credits__person_id=p["person"]).distinct()
        if p.get("hard_drive"):
            qs = qs.filter(files__hard_drive_id=p["hard_drive"]).distinct()
        if p.get("year"):
            qs = qs.filter(year=int(p["year"]))
        ordering = p.get("ordering", "-created_at")
        # "id" as a tie-breaker keeps page boundaries stable when many rows
        # share the same value (e.g. items created in one bulk import).
        return qs.order_by(ordering, "id")

    @action(detail=True, methods=["post"], url_path="refresh-seasons")
    def refresh_seasons(self, request, pk=None):
        """Add placeholder seasons IMDb lists but we lack (one request).

        Never deletes or changes seasons. Updates ``episodes_total``.
        """
        item = self.get_object()
        if item.media_type != "series":
            return _bad_request("Only series have seasons")
        try:
            listing = adapter.scrape_season_list(item.imdb_id)
        except adapter.ImdbScrapeError as exc:
            return _imdb_error(exc)

        created = []
        with transaction.atomic():
            for number in listing["season_numbers"]:
                if not number.isdigit():  # IMDb also lists "unknown"
                    continue
                _, was_created = Season.objects.get_or_create(
                    media_item=item, season_number=int(number),
                    defaults={"title": f"Season {number}"})
                if was_created:
                    created.append(int(number))
            if listing["episode_total"] is not None:
                item.episodes_total = listing["episode_total"]
                item.save(update_fields=["episodes_total", "updated_at"])
            link_series(item)
        item = self.get_queryset().get(pk=item.pk)
        return Response({
            "created": created,
            "series": self.get_serializer(item).data,
            "warnings": listing["warnings"],
        })

    @action(detail=True, methods=["post"], url_path="assign-file")
    def assign_file(self, request, pk=None):
        """Choose a series file's episode by hand, or remove the choice.

        ``{file, season, episode, last_episode?}`` or ``{file, clear: true}``.
        """
        item = self.get_object()
        if item.media_type != "series":
            return _bad_request("Only series have episodes")
        data = request.data
        try:
            file = item.files.get(pk=int(data.get("file")))
            if not data.get("clear"):
                season = item.seasons.get(pk=int(data.get("season")))
                first = int(data.get("episode"))
                last = data.get("last_episode")
                last = None if last in (None, "") else int(last)
        except (TypeError, ValueError, ObjectDoesNotExist):
            return _bad_request("Choose a file, a season and an episode number of this series")
        try:
            if data.get("clear"):
                episodes.unassign(file)
            else:
                episodes.assign(file, season, first, last)
        except episodes.AssignError as exc:
            return _bad_request(str(exc))
        item = self.get_queryset().get(pk=item.pk)
        return Response(self.get_serializer(item).data)

    @action(detail=True, methods=["post"], url_path="subtitle-tick")
    def subtitle_tick(self, request, pk=None):
        """The user's own answer: ``{file, lang: "fa"|"en", has: true|false|null}``.

        null removes it, so the file goes back to what the scan found.
        """
        item = self.get_object()
        data = request.data
        lang, has = data.get("lang"), data.get("has")
        if lang not in subtitles.LANGUAGES or "has" not in data or not (
                has is None or isinstance(has, bool)):
            return _bad_request("Choose a language and yes, no or automatic")
        try:
            file = item.files.get(pk=int(data.get("file")))
        except (TypeError, ValueError, ObjectDoesNotExist):
            return _bad_request("Choose a file of this title")
        ticks = dict(file.subtitle_ticks or {})
        if has is None:
            ticks.pop(lang, None)
        else:
            ticks[lang] = has
        file.subtitle_ticks = ticks
        file.save(update_fields=["subtitle_ticks", "updated_at"])
        item = self.get_queryset().get(pk=item.pk)
        return Response(self.get_serializer(item).data)

    @action(detail=False, methods=["post"], url_path="bulk-delete")
    def bulk_delete(self, request):
        ids = request.data.get("ids", [])
        deleted, _ = MediaItem.objects.filter(id__in=ids).delete()
        return Response({"deleted": deleted})

    @action(detail=False, methods=["post"], url_path="bulk-add-genres")
    def bulk_add_genres(self, request):
        ids = request.data.get("ids", [])
        genre_ids = request.data.get("genre_ids", [])
        items = MediaItem.objects.filter(id__in=ids)
        for it in items:
            it.genres.add(*genre_ids)
        return Response({"updated": items.count()})

    @action(detail=False, methods=["post"], url_path="bulk-add-tags")
    def bulk_add_tags(self, request):
        ids = request.data.get("ids", [])
        tag_ids = request.data.get("tag_ids", [])
        items = MediaItem.objects.filter(id__in=ids)
        for it in items:
            it.tags.add(*tag_ids)
        return Response({"updated": items.count()})

    @action(detail=False, methods=["post"], url_path="bulk-move-files")
    def bulk_move_files(self, request):
        ids = request.data.get("ids", [])
        target = request.data.get("hard_drive_id")
        drive = HardDrive.objects.filter(id=target).first()

        # A file given another drive by hand no longer matches what was scanned.
        files = MediaFile.objects.filter(media_item_id__in=ids)
        updated = files.exclude(hard_drive=drive).update(
            hard_drive=drive, folder=None, relative_path="", missing_since=None,
            subtitle_files=[])
        return Response({"moved": updated})

    @action(detail=True, methods=["post"], url_path="toggle-watch")
    def toggle_watch(self, request, *args, **kwargs):
        item = self.get_object()
        item.watch_status = "watched" if item.watch_status != "watched" else "unwatched"
        item.save(update_fields=["watch_status", "updated_at"])
        return Response(self.get_serializer(item).data)

    @action(detail=True, methods=["post"], url_path="watchlist")
    def watchlist(self, request, *args, **kwargs):
        """Add/remove a context to/from the watchlist."""
        item = self.get_object()
        context = request.data.get("context", "none")
        item.watchlist_context = context
        item.watchlist_added_at = timezone.now() if context != "none" else None
        item.save(update_fields=["watchlist_context", "watchlist_added_at", "updated_at"])
        return Response(self.get_serializer(item).data)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def episode_toggle(request, pk):
    """PATCH-free quick toggle for a single episode (SeriesTree checkbox)."""
    from .models import Episode

    ep = Episode.objects.get(pk=pk)
    if ep.episode_number == UNAIRED_EPISODE:
        return _bad_request("Episode 0 is un-aired and cannot be marked watched")
    ep.watch_status = "watched" if ep.watch_status != "watched" else "unwatched"
    ep.save(update_fields=["watch_status", "updated_at"])
    recompute_season(ep.season)
    recompute_series(ep.season.media_item)
    return Response({"id": str(ep.id), "watch_status": ep.watch_status})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def season_recompute(request, pk):
    season = Season.objects.get(pk=pk)
    recompute_season(season)
    recompute_series(season.media_item)
    return Response(SeasonSerializer(season).data)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def bulk_import(request):
    """Excel/CSV/Clipboard rows -> MediaItems with duplicate detection.

    Body: {"rows": [{title_en, imdb_id?, year?, genres[], tags[],
                     file_path?, hard_drive_label?, skip_duplicates?}, ...]}
    """
    serializer = BulkImportSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    created, updated, skipped, errors = 0, 0, 0, []
    default_mode = serializer.validated_data.get("mode", "skip")

    with transaction.atomic():
        for idx, row in enumerate(serializer.validated_data["rows"]):
            row_mode = row.get("mode") or default_mode
            try:
                with transaction.atomic():  # a failed row leaves nothing behind
                    outcome = _import_row(row, row_mode)
            except Exception as exc:  # noqa: BLE001 - report per-row failures
                errors.append({"row": idx, "error": str(exc)})
                continue
            if outcome == "created":
                created += 1
            elif outcome == "updated":
                updated += 1
            else:
                skipped += 1

    return Response({"created": created, "updated": updated, "skipped": skipped,
                     "total": len(serializer.validated_data["rows"]),
                     "errors": errors})


def _import_row(row, mode):
    """Save one imported row. Returns "created", "updated" or "skipped"."""
    title = (row.get("title_en") or "").strip()
    imdb_id = (row.get("imdb_id") or "").strip()
    year = row.get("year")

    dup = MediaItem.objects.filter(imdb_id=imdb_id).first() if imdb_id else None
    if dup is None and title:
        dup = MediaItem.objects.filter(title_en__iexact=title, year=year).first()
        # Two different IMDb ids are two different titles.
        if dup and imdb_id and mode == "create":
            dup = None
    if dup and mode == "skip" and row.get("skip_duplicates", True):
        return "skipped"
    if dup and mode == "create":
        if imdb_id and dup.imdb_id == imdb_id:
            raise ValueError(f"A title with IMDb id {imdb_id} already exists")
        dup = None  # "create anyway": same title and year, no IMDb id given

    if dup is None:
        item = MediaItem.objects.create(
            imdb_id=imdb_id or _placeholder_imdb_id(),
            title_en=title or imdb_id,
            title_original=row.get("title_original", ""),
            year=year,
            media_type=row.get("media_type", "movie"),
        )
    else:
        item = dup
        changes = {"title_en": title, "title_original": row.get("title_original"),
                   "year": year, "media_type": row.get("media_type")}
        for name, value in changes.items():
            if value:  # an empty cell keeps the stored value
                setattr(item, name, value)
        item.save()

    for gname in row.get("genres", []):
        if gname.strip():
            genre = (Genre.objects.filter(name__iexact=gname.strip()).first()
                     or Genre.objects.create(name=gname.strip(), imdb_genre_id=None))
            item.genres.add(genre)
    for tname in row.get("tags", []):
        if tname.strip():
            tag, _ = Tag.objects.get_or_create(name=tname.strip())
            item.tags.add(tag)
    fpath = (row.get("file_path") or "").strip()
    if fpath:
        drive = HardDrive.objects.filter(label=row.get("hard_drive_label") or "").first()
        MediaFile.objects.update_or_create(
            media_item=item, file_path=fpath,
            defaults={"file_name": fpath.replace("\\", "/").split("/")[-1],
                      "hard_drive": drive},
        )
    return "updated" if dup else "created"


def _placeholder_imdb_id():
    number = 5000000 + MediaItem.objects.count()
    while MediaItem.objects.filter(imdb_id=f"tt{number:07d}").exists():
        number += 1
    return f"tt{number:07d}"


# ---------------------------------------------------------------------------
# Phase 6: Hard-drive scan & IMDb matcher/scraper endpoints
# ---------------------------------------------------------------------------

@api_view(["POST"])
@permission_classes([IsAuthenticated])
def scan(request):
    """Recursively scan a server-visible folder for MKV/MP4 files.

    Body: {"path": "/mnt/hdd1", "max_files": 5000}
    Returns grouped movie/series candidates ready for user verification plus
    per-group IMDb search hints (title_guess/year). Nothing is written to the DB.
    """
    path = (request.data.get("path") or "").strip()
    if not path:
        return Response({"error": "path is required"}, status=status.HTTP_400_BAD_REQUEST)
    try:
        max_files = int(request.data.get("max_files", 5000))
    except (TypeError, ValueError):
        max_files = 5000
    try:
        groups, stats = scan_directory(path, max_files=max_files)
    except ValueError as e:
        return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    return Response({"path": path, "groups": groups, "stats": stats})


def _imdb_error(exc):
    """A scraper exception as {"error", "code"} with a matching HTTP status."""
    if isinstance(exc, adapter.ImdbBlockedError):
        code, http = "imdb_blocked", status.HTTP_503_SERVICE_UNAVAILABLE
    elif isinstance(exc, adapter.ImdbNotFoundError):
        code, http = "imdb_not_found", status.HTTP_404_NOT_FOUND
    else:
        code, http = "imdb_error", status.HTTP_502_BAD_GATEWAY
    return Response({"error": str(exc), "code": code}, status=http)


def _bad_request(message):
    return Response({"error": message, "code": "bad_request"},
                    status=status.HTTP_400_BAD_REQUEST)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def imdb_search(request):
    """IMDb candidate list for user verification.

    Query params: q (required), year, type=movie|series.
    Also supports ?imdb_id=tt####### to fetch full scraped details directly.
    """
    imdb_id = (request.query_params.get("imdb_id") or "").strip()
    q = (request.query_params.get("q") or "").strip()
    if not imdb_id and not q:
        return _bad_request("q or imdb_id is required")
    year = request.query_params.get("year")
    if year and not year.isdecimal():
        return _bad_request("year must be a number")
    try:
        if imdb_id:
            details = get_title_details(imdb_id)
            if details is None:
                return Response(
                    {"error": f"No IMDb data for {imdb_id}", "code": "imdb_not_found"},
                    status=status.HTTP_404_NOT_FOUND)
            return Response({"imdb_id": imdb_id, "details": details})
        candidates = search_titles(
            q, int(year) if year else None, request.query_params.get("type"))
    except adapter.ImdbScrapeError as exc:
        return _imdb_error(exc)
    return Response({"query": q, "candidates": candidates})


@api_view(["GET", "PUT", "DELETE"])
@permission_classes([IsAuthenticated])
def imdb_credentials(request):
    """The aws-waf-token and User-Agent used for scraping.

    The token can be written and removed but is never sent back.
    """
    if request.method == "PUT":
        values = {}
        for key in ("aws_waf_token", "user_agent"):
            value = request.data.get(key)
            if value is None:
                continue
            if not isinstance(value, str) or len(value) > 8000 \
                    or any(ch in value.strip() for ch in "\r\n"):
                return _bad_request(f"{key} must be a single line of text")
            values[key] = value
        adapter.set_request_credentials(**values)
    elif request.method == "DELETE":
        adapter.clear_request_credentials()
    return Response(adapter.credentials_status())


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def imdb_test(request):
    """Read one title page to check that the credentials work."""
    imdb_id = str(request.data.get("imdb_id") or "").strip()
    try:
        return Response(adapter.check_connection(*([imdb_id] if imdb_id else [])))
    except adapter.ImdbScrapeError as exc:
        return _imdb_error(exc)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def bulk_match(request):
    """Batch query processing & matching (User Story 3).

    Body: {"lines": ["tt10370710", "The.Matrix.1999.1080p.BluRay.x264.mkv", ...],
           "delay_ms": 300}
    Accepts a mixed bulk list — one item per line (exact IMDb id, IMDb URL,
    clean title, or messy release filename). Each line is stripped of release
    artifacts, resolved through the IMDb /find/ search pipeline (User Story 2)
    and returned as a review table of suggested matches with confidence
    scores and ranked candidates. Nothing is written to the DB; confirmed
    rows are imported through /ingest/ (User Story 1 applied in bulk).
    """
    lines = request.data.get("lines")
    if isinstance(lines, str):
        lines = lines.splitlines()
    lines = [str(l) for l in (lines or []) if str(l).strip()]
    if not lines:
        return Response({"error": "lines[] is required"},
                        status=status.HTTP_400_BAD_REQUEST)
    if len(lines) > 500:
        return Response({"error": "too many lines (max 500 per batch)"},
                        status=status.HTTP_400_BAD_REQUEST)
    try:
        delay_ms = min(max(int(request.data.get("delay_ms", 300)), 0), 5000)
    except (TypeError, ValueError):
        delay_ms = 300
    rows, summary = bulk_match_lines(lines, delay_ms=delay_ms)
    return Response({"rows": rows, "summary": summary})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def ingest(request):
    """Ingest user-verified scan selections into the database.

    Body: {"selections": [{imdb_id, kind, title_guess, year,
                           files:[...] | seasons:[{season, episodes:[...]}]}]}
    Scrapes IMDb metadata per selection and writes MediaItem, Genre, Tag,
    Person, Credit, Season, Episode and MediaFile rows. Each selection succeeds
    or fails on its own; see ``ingest_selections`` for the result fields.
    """
    selections = request.data.get("selections")
    if not isinstance(selections, list) or not selections \
            or not all(isinstance(s, dict) for s in selections):
        return _bad_request("selections[] is required")
    results = ingest_selections(selections)
    return Response({"results": results,
                     "blocked": any(r["blocked"] for r in results)})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def snapshot(request):
    """The whole archive in one response (no pagination).

    Used by the frontend to keep an up-to-date offline copy. Every collection
    uses the same serializers as the list endpoints, so the frontend mappers
    work unchanged. ``generated_at`` and the per-row ``updated_at`` fields are
    what a later sync feature will build on.
    """
    media = MediaItemViewSet.queryset.order_by("-created_at", "id")
    genres = Genre.objects.select_related("parent_genre").order_by("id")
    data = {
        "schema_version": 1,
        "generated_at": timezone.now().isoformat(),
        "media": MediaItemSerializer(media, many=True).data,
        "genres": GenreSerializer(genres, many=True).data,
        "tags": TagSerializer(Tag.objects.order_by("id"), many=True).data,
        "persons": PersonSerializer(Person.objects.order_by("id"), many=True).data,
        "hard_drives": HardDriveSerializer(HardDrive.objects.order_by("id"), many=True).data,
    }
    data["counts"] = {
        key: len(data[key]) for key in ("media", "genres", "tags", "persons", "hard_drives")
    }
    return Response(data)


def _reread_subtitles(drive):
    """Renaming changed the subtitle files' names too: list them again."""
    try:
        subtitles.refresh(drive)
    except (drives.DriveError, OSError):
        pass  # the next scan does it


class RenameViewSet(viewsets.ViewSet):
    """Standard folder names (M8). Everything here looks at local disks."""

    permission_classes = [IsAuthenticated, IsLocalRequest]

    def _drive(self, value):
        try:
            return HardDrive.objects.get(pk=int(value))
        except (TypeError, ValueError, HardDrive.DoesNotExist):
            return None

    def list(self, request):
        """Preview: ?drive=<id>&update=1 to include rating and genre changes."""
        drive = self._drive(request.query_params.get("drive"))
        if drive is None:
            return _bad_request("Choose a drive")
        try:
            return Response(rename.preview(
                drive, update=request.query_params.get("update") == "1"))
        except (drives.DriveError, OSError) as exc:
            return _bad_request(str(exc))

    @action(detail=False, methods=["post"])
    def apply(self, request):
        """{drive, update, rows: [{folder, token}]}, as shown in the preview."""
        drive = self._drive(request.data.get("drive"))
        try:
            wanted = [(int(r["folder"]), str(r["token"])) for r in request.data["rows"]]
        except (KeyError, TypeError, ValueError):
            wanted = []
        if drive is None or not wanted:
            return _bad_request("Choose a drive and at least one folder")
        try:
            result = rename.apply(drive, wanted, update=bool(request.data.get("update")))
            _reread_subtitles(drive)
            return Response(result)
        except (drives.DriveError, rename.RenameError, OSError) as exc:
            return _bad_request(str(exc))

    @action(detail=False, methods=["get"])
    def history(self, request):
        return Response({"batches": rename.history()})

    @action(detail=False, methods=["post"])
    def undo(self, request):
        try:
            batch = uuid.UUID(str(request.data.get("batch")))
        except ValueError:
            return _bad_request("Choose a batch")
        try:
            result = rename.undo(batch)
            operation = FileOperation.objects.filter(batch_id=batch).first()
            _reread_subtitles(operation.drive)
            return Response(result)
        except (drives.DriveError, rename.RenameError, OSError) as exc:
            return _bad_request(str(exc))
