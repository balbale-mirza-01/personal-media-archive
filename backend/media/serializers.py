"""DRF serializers for Media KArchive.

Nested writes are supported for MediaItem (genres/tags/credits/files/seasons)
so the frontend can save a full entity in one PUT, matching the shape it
already uses in localStorage today.
"""
import re

from django.db import transaction
from django.utils import timezone
from django.db.models import Count
from rest_framework import serializers
from rest_framework.validators import UniqueValidator

from . import subtitles
from .bulk_import import next_local_id
from .filename_parser import is_local_id
from .models import (
    Credit,
    Episode,
    Genre,
    HardDrive,
    MediaFile,
    MediaItem,
    Person,
    Season,
    Tag,
    Watchlist,
    WatchlistEntry,
)


def _stand_in(data, instance, model, field):
    """A blank IMDb id becomes "local-N", never a made-up real-looking one.

    The column is unique, so it cannot simply stay empty.
    """
    if instance is None:
        if data.get(field):
            return
    elif field not in data or data[field]:
        return
    elif is_local_id(getattr(instance, field)):
        data[field] = getattr(instance, field)
        return
    data[field] = next_local_id(model, field)


class HardDriveSerializer(serializers.ModelSerializer):
    id = serializers.CharField(read_only=True)
    # Scanned files not linked to a title yet.
    waiting_files = serializers.SerializerMethodField()
    # The title folders added from scans, so they can be listed offline too.
    folders = serializers.SerializerMethodField()

    def get_folders(self, drive):
        return [{
            "id": str(f.id), "relative_path": f.relative_path, "kind": f.kind,
            "state": f.state, "present": f.present,
            "media_item_id": str(f.media_item_id) if f.media_item_id else None,
            "parsed_title": f.parsed_title, "parsed_year": f.parsed_year,
            "file_count": f.file_count,
        } for f in drive.folders.annotate(file_count=Count("files"))
                                .order_by("relative_path")]

    def get_waiting_files(self, drive):
        return drive.files.filter(media_item=None).count()

    class Meta:
        model = HardDrive
        fields = [
            "id", "label", "name", "mount_path", "is_connected",
            "total_size_gb", "free_size_gb", "volume_serial", "volume_label",
            "library_root", "last_scan_at", "created_at", "updated_at",
            "waiting_files", "folders",
        ]
        # Set by registering the drive, not typed in.
        read_only_fields = [
            "mount_path", "is_connected", "total_size_gb", "free_size_gb",
            "volume_serial", "volume_label", "library_root", "last_scan_at",
        ]
        validators = []  # the volume/folder rule is checked in drives.bind


class GenreSerializer(serializers.ModelSerializer):
    id = serializers.CharField(read_only=True)
    parent_genre_id = serializers.PrimaryKeyRelatedField(
        source="parent_genre", queryset=Genre.objects.all(),
        allow_null=True, required=False,
    )
    imdb_genre_id = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, max_length=20,
        validators=[UniqueValidator(
            queryset=Genre.objects.all(),
            message="Another genre already uses this IMDb id.")],
    )

    def validate_imdb_genre_id(self, value):
        if not value:
            return None
        if not re.fullmatch(r"in\d{7,10}", value):
            raise serializers.ValidationError("Use the form in0000001, or leave it empty.")
        return value

    class Meta:
        model = Genre
        fields = [
            "id", "imdb_genre_id", "name", "description", "genre_type",
            "parent_genre_id", "created_at", "updated_at",
        ]


class TagSerializer(serializers.ModelSerializer):
    id = serializers.CharField(read_only=True)

    class Meta:
        model = Tag
        fields = ["id", "name", "color", "created_at", "updated_at"]


class PersonSerializer(serializers.ModelSerializer):
    id = serializers.CharField(read_only=True)
    full_name = serializers.CharField(read_only=True)

    class Meta:
        model = Person
        fields = [
            "id", "imdb_person_id", "first_name", "last_name", "full_name",
            "original_name",
            "roles", "bio", "profile_image_url", "birth_date", "death_date",
            "nationality", "created_at", "updated_at",
        ]
        extra_kwargs = {
            "first_name": {"allow_blank": False},
            "imdb_person_id": {"required": False, "allow_blank": True},
        }

    def create(self, validated_data):
        _stand_in(validated_data, None, Person, "imdb_person_id")
        return super().create(validated_data)

    def update(self, instance, validated_data):
        _stand_in(validated_data, instance, Person, "imdb_person_id")
        return super().update(instance, validated_data)

    def validate(self, attrs):
        """Require at least one of first/last name to be non-blank."""
        data = super().validate(attrs)
        instance = self.instance
        first = (data.get("first_name")
                 if "first_name" in data
                 else getattr(instance, "first_name", "") or "")
        last = (data.get("last_name")
                if "last_name" in data
                else getattr(instance, "last_name", "") or "")
        if not (first.strip() or last.strip()):
            raise serializers.ValidationError(
                {"first_name": ["This field may not be blank."]}
            )
        return data


class CreditSerializer(serializers.ModelSerializer):
    person = PersonSerializer(read_only=True)

    class Meta:
        model = Credit
        fields = ["id", "person", "role", "character_name", "order"]


class EpisodeSerializer(serializers.ModelSerializer):
    id = serializers.CharField(read_only=True)

    class Meta:
        model = Episode
        fields = [
            "id", "episode_number", "imdb_id", "title", "air_date",
            "runtime_minutes", "overview", "still_url",
            "imdb_rating", "imdb_votes", "personal_rating", "watch_status",
        ]


class SeasonSerializer(serializers.ModelSerializer):
    id = serializers.CharField(read_only=True)
    episodes = EpisodeSerializer(many=True, read_only=True)

    class Meta:
        model = Season
        fields = [
            "id", "season_number", "imdb_id", "title", "year", "overview",
            "poster_url", "avg_imdb_rating", "watched_count", "episode_count",
            "episodes_synced_at", "episodes",
        ]
        read_only_fields = ["episodes_synced_at"]


class MediaFileSerializer(serializers.ModelSerializer):
    id = serializers.CharField(read_only=True)
    subtitles = serializers.SerializerMethodField()
    hard_drive_id = serializers.PrimaryKeyRelatedField(
        source="hard_drive", queryset=HardDrive.objects.all(),
        allow_null=True, required=False,
    )

    class Meta:
        model = MediaFile
        fields = [
            "id", "file_path", "file_name", "file_size_bytes", "quality",
            "source", "codec", "version_tag", "is_multi_part", "part_number",
            "hard_drive_id", "episode", "missing_since",
            "season_number", "episode_number", "last_episode_number",
            "subtitle_files", "subtitle_ticks", "subtitles", "move_to", "to_delete",
        ]
        read_only_fields = [  # set by the drive scan and by their own actions
            "missing_since", "season_number", "episode_number", "last_episode_number",
            "subtitle_files", "subtitle_ticks", "move_to", "to_delete"]

    def get_subtitles(self, obj):
        return subtitles.available(obj)


class WatchlistSerializer(serializers.ModelSerializer):
    id = serializers.CharField(read_only=True)
    name = serializers.CharField(max_length=60)

    class Meta:
        model = Watchlist
        fields = ["id", "name"]

    def validate_name(self, value):
        value = " ".join(value.split())
        # ";" and "," separate list names in an import file; "none" means no list.
        if ";" in value or "," in value or value.casefold() == "none":
            raise serializers.ValidationError('A name cannot be "none" or contain ; or ,')
        others = Watchlist.objects.exclude(pk=getattr(self.instance, "pk", None))
        if value.casefold() in {n.casefold() for n in others.values_list("name", flat=True)}:
            raise serializers.ValidationError("There is already a list with this name")
        return value


class WatchlistEntrySerializer(serializers.Serializer):
    watchlist = serializers.PrimaryKeyRelatedField(
        queryset=Watchlist.objects.all(), pk_field=serializers.IntegerField())
    added_at = serializers.DateTimeField(
        required=False, allow_null=True, input_formats=["iso-8601", "%Y-%m-%d"])

    def to_representation(self, entry):
        return {"watchlist": str(entry.watchlist_id),
                "added_at": timezone.localtime(entry.added_at).isoformat()}


def set_watchlists(item, entries):
    """Make the title's lists exactly ``entries``; a kept one keeps its date."""
    have = {e.watchlist_id: e for e in WatchlistEntry.objects.filter(media_item=item)}
    wanted = {e["watchlist"].pk: e for e in entries}
    WatchlistEntry.objects.filter(
        media_item=item, watchlist_id__in=have.keys() - wanted.keys()).delete()
    for pk, data in wanted.items():
        added = data.get("added_at")
        if pk not in have:
            WatchlistEntry.objects.create(
                media_item=item, watchlist_id=pk, added_at=added or timezone.now())
        elif added and timezone.localdate(added) != timezone.localdate(have[pk].added_at):
            have[pk].added_at = added
            have[pk].save(update_fields=["added_at"])
    # The prefetched rows are out of date now.
    getattr(item, "_prefetched_objects_cache", {}).pop("watchlist_entries", None)


class MediaItemSerializer(serializers.ModelSerializer):
    id = serializers.CharField(read_only=True)
    genres = GenreSerializer(many=True, read_only=True)
    tags = TagSerializer(many=True, read_only=True)
    credits = CreditSerializer(many=True, read_only=True)
    files = MediaFileSerializer(many=True, read_only=True)
    seasons = SeasonSerializer(many=True, read_only=True)

    # Write-side convenience fields (frontend sends ids / nested payloads)
    genre_ids = serializers.PrimaryKeyRelatedField(
        queryset=Genre.objects.all(), many=True, required=False, write_only=True
    )
    tag_ids = serializers.PrimaryKeyRelatedField(
        queryset=Tag.objects.all(), many=True, required=False, write_only=True
    )
    season_payloads = serializers.ListField(
        child=serializers.DictField(), required=False, write_only=True
    )
    # [{"watchlist": id, "added_at": date or time}]; replaces the whole set.
    watchlist_entries = WatchlistEntrySerializer(many=True, required=False)
    file_payloads = serializers.ListField(
        child=serializers.DictField(), required=False, write_only=True
    )
    credit_payloads = serializers.ListField(
        child=serializers.DictField(), required=False, write_only=True
    )

    class Meta:
        model = MediaItem
        fields = [
            "id", "imdb_id", "media_type", "title_en", "title_original",
            "year", "end_year", "mpa_rating", "runtime_minutes", "aspect_ratio",
            "languages", "countries", "synopsis", "poster_url",
            "genres", "genre_ids", "tags", "tag_ids", "credits",
            "imdb_rating", "imdb_votes", "personal_rating", "episodes_total",
            "watch_status", "watchlist_entries",
            "parents_guide", "parents_guide_notes", "parental_notes", "notes",
            "imdb_genres", "details_fetched_at",
            "files", "seasons", "season_payloads",
            "file_payloads", "credit_payloads",
            "created_at", "updated_at",
        ]
        extra_kwargs = {"imdb_id": {"required": False, "allow_blank": True}}
        read_only_fields = ["episodes_total", "imdb_genres", "details_fetched_at"]

    def _apply_relations(self, instance):
        initial = self.initial_data or {}
        rel = getattr(self, "_relation_data", {})
        if "genre_ids" in initial:
            instance.genres.set(rel.get("genre_ids", []))
        if "tag_ids" in initial:
            instance.tags.set(rel.get("tag_ids", []))
        payload = rel.get("season_payloads") or initial.get("season_payloads")
        if payload:
            self._sync_seasons(instance, payload)
        fpayload = rel.get("file_payloads")
        if fpayload is not None:
            self._sync_files(instance, fpayload)
        cpayload = rel.get("credit_payloads")
        if cpayload is not None:
            self._sync_credits(instance, cpayload)

    def _sync_files(self, instance, payloads):
        """Make the item's file rows match a nested payload, row by row.

        A row is matched by id, else by drive and path, and updated in place,
        so what the scanner stored on it survives a save. A field the payload
        leaves out keeps its value. Rows missing from the payload are deleted.
        """
        episode_map = {}
        for season in instance.seasons.prefetch_related("episodes"):
            for ep in season.episodes.all():
                episode_map[f"{season.season_number}x{ep.episode_number}"] = ep
        drive_ids = set(HardDrive.objects.values_list("id", flat=True))
        remaining = {f.id: f for f in MediaFile.objects.filter(media_item=instance)}

        def as_int(value):
            try:
                return int(value)
            except (TypeError, ValueError):
                return None

        def fields_of(fdata):
            found = {}
            if "hard_drive_id" in fdata:
                drive_id = as_int(fdata["hard_drive_id"])
                found["hard_drive_id"] = drive_id if drive_id in drive_ids else None
            for name in ("file_path", "file_name", "quality", "source", "codec"):
                if name in fdata:
                    found[name] = fdata[name] or ""
            if "file_size_bytes" in fdata:
                found["file_size_bytes"] = fdata["file_size_bytes"]
            if "version_tag" in fdata:
                tag = str(fdata["version_tag"] or "").lower()
                found["version_tag"] = (
                    tag if tag in dict(MediaFile.VERSION_TAG_CHOICES) else "")
            if "is_multi_part" in fdata:
                found["is_multi_part"] = bool(fdata["is_multi_part"])
            if "part_number" in fdata:
                found["part_number"] = fdata["part_number"] or 1
            if fdata.get("episode_ref") in episode_map:  # e.g. "1x03"
                found["episode"] = episode_map[fdata["episode_ref"]]
            elif "episode" in fdata:
                found["episode"] = Episode.objects.filter(
                    pk=as_int(fdata["episode"]), season__media_item=instance).first()
            return found

        matched, unmatched = [], []
        for fdata in payloads:
            row = remaining.pop(as_int(fdata.get("id")), None)
            (matched if row else unmatched).append((row, fdata) if row else fdata)
        new = []
        for fdata in unmatched:
            drive_id = as_int(fdata.get("hard_drive_id"))
            path = fdata.get("file_path") or ""
            row = next((f for f in remaining.values()
                        if f.hard_drive_id == drive_id and f.file_path == path), None)
            if row:
                matched.append((remaining.pop(row.id), fdata))
            else:
                new.append(fdata)

        # Delete first, so a new row can take over a removed row's place.
        MediaFile.objects.filter(pk__in=remaining).delete()
        for row, fdata in matched:
            fields = fields_of(fdata)
            moved = any(
                name in fields and fields[name] != getattr(row, name)
                for name in ("hard_drive_id", "file_path"))
            if moved:  # edited by hand: the next scan has to find it again
                row.folder, row.relative_path, row.missing_since = None, "", None
                row.move_to = None
                row.subtitle_files = []  # they were beside the old file
            for name, value in fields.items():
                setattr(row, name, value)
            row.save()
        for fdata in new:
            fields = fields_of(fdata)
            fields.setdefault("part_number", 1)
            MediaFile.objects.create(media_item=instance, **fields)

    def _sync_credits(self, instance, payloads):
        """Replace cast/crew from [{person, role, character_name, order}]"""
        from .models import Credit

        instance.credits.all().delete()
        valid_roles = dict(Credit.CREDIT_ROLE_CHOICES)
        for i, cdata in enumerate(payloads):
            person_id = cdata.get("person") or cdata.get("person_id")
            if not person_id:
                continue
            try:
                person = Person.objects.get(pk=person_id)
            except (Person.DoesNotExist, ValueError, TypeError):
                continue
            role = cdata.get("role", "actor")
            if role not in valid_roles:
                role = "actor"
            Credit.objects.create(
                media_item=instance,
                person=person,
                role=role,
                character_name=cdata.get("character_name", "") or "",
                order=cdata.get("order", i),
            )

    def to_internal_value(self, data):
        ret = super().to_internal_value(data)
        # Keep relation payloads for post-save handling; strip them from the
        # dict passed to Model.create()/update() by keeping a copy here.
        self._relation_data = {
            k: ret.pop(k)
            for k in (
                "genre_ids",
                "tag_ids",
                "season_payloads",
                "file_payloads",
                "credit_payloads",
            )
            if k in ret
        }
        return ret

    def _sync_seasons(self, item, payloads):
        """Make the season/episode tree match the payload, row by row.

        Rows are matched by season number and episode number and updated in
        place, so ids and the files linked to episodes survive a save. Only
        seasons and episodes missing from the payload are deleted. A field the
        payload leaves out keeps its stored value.
        """
        from .selectors import recompute_season

        season_fields = ("imdb_id", "title", "year", "overview", "poster_url")
        episode_fields = (
            "imdb_id", "title", "air_date", "runtime_minutes", "overview",
            "still_url", "imdb_rating", "imdb_votes", "personal_rating",
            "watch_status",
        )
        text_fields = {"imdb_id", "title", "overview", "poster_url", "still_url"}
        valid_status = {value for value, _ in Episode.WATCH_STATUS_CHOICES}

        def values(data, names):
            found = {}
            for name in names:
                if name not in data:
                    continue
                value = data[name]
                if name in text_fields:
                    value = value or ""
                if name == "air_date" and value == "":
                    value = None
                if name == "watch_status" and value not in valid_status:
                    continue
                found[name] = value
            return found

        def number(value, default):
            try:
                return int(value if value is not None else default)
            except (TypeError, ValueError):
                return None

        existing = {s.season_number: s for s in item.seasons.all()}
        kept = set()
        for sdata in payloads:
            season_number = number(sdata.get("season_number"), 1)
            if season_number is None:
                continue
            kept.add(season_number)
            fields = values(sdata, season_fields)
            season = existing.get(season_number)
            if season is None:
                season = Season.objects.create(
                    media_item=item, season_number=season_number, **fields)
                existing[season_number] = season
            elif fields:
                for name, value in fields.items():
                    setattr(season, name, value)
                season.save()

            old = {e.episode_number: e for e in season.episodes.all()}
            seen = set()
            for edata in sdata.get("episodes") or []:
                episode_number = number(edata.get("episode_number"), 0)
                if episode_number is None:
                    continue
                seen.add(episode_number)
                fields = values(edata, episode_fields)
                episode = old.get(episode_number)
                if episode is None:
                    old[episode_number] = Episode.objects.create(
                        season=season, episode_number=episode_number, **fields)
                elif fields:
                    for name, value in fields.items():
                        setattr(episode, name, value)
                    episode.save()
            season.episodes.exclude(episode_number__in=seen).delete()
            recompute_season(season)
        item.seasons.exclude(season_number__in=kept).delete()

    def create(self, validated_data):
        entries = validated_data.pop("watchlist_entries", None)
        with transaction.atomic():
            _stand_in(validated_data, None, MediaItem, "imdb_id")
            instance = super().create(validated_data)
            self._apply_relations(instance)
            if entries:
                set_watchlists(instance, entries)
        return instance

    def update(self, instance, validated_data):
        entries = validated_data.pop("watchlist_entries", None)
        with transaction.atomic():
            _stand_in(validated_data, instance, MediaItem, "imdb_id")
            instance = super().update(instance, validated_data)
            self._apply_relations(instance)
            if entries is not None:
                set_watchlists(instance, entries)
        return instance


class BulkImportSerializer(serializers.Serializer):
    """The rows are read cell by cell in ``bulk_import``, not rejected here."""

    rows = serializers.ListField(child=serializers.DictField())
    mode = serializers.ChoiceField(
        choices=["create", "skip", "update"], required=False, default="skip"
    )
