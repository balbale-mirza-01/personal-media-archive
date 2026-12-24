"""Ingest: turn verified scan groups + IMDb metadata into database entities.

A "selection" is one scanned group the user verified against a chosen IMDb id:
    {imdb_id, kind: "movie"|"series", title_guess, year, files | seasons}

Rules:
  - MediaItem keyed by imdb_id; existing items are enriched, never duplicated.
  - Persons keyed by nm id; credits written as director/creator/actor rows.
  - Genres matched by IMDb id, then name. IMDb franchises become Tags.
  - Series -> an empty Season per IMDb season, plus Season + Episode rows for
    scanned files; rollups recomputed via selectors.
  - MediaFile rows created per file (deduped by media_item + file_path);
    episode-linked files attach to their Episode row.
  - Files whose path starts with a HardDrive.mount_path are linked to that drive.

IMDb is read outside any transaction; each selection is then written in its own.
One failure does not undo the others, and after IMDb blocks a request the
remaining selections are skipped.
"""
import logging
import os
import re

from django.db import transaction
from django.utils import timezone

from .imdb import adapter
from .imdb_client import get_title_details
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
)
from .selectors import recompute_season, recompute_series

log = logging.getLogger(__name__)

# Real IMDb interest ids are small numbers such as in0000162. Older versions of
# this app invented others (in4821937, in0456789), which are not real.
REAL_GENRE_ID = re.compile(r"^in000\d{4}$")


def is_invented_genre_id(imdb_genre_id):
    return bool(imdb_genre_id) and not REAL_GENRE_ID.match(imdb_genre_id)


def _split_name(name):
    """Split a full IMDb person name into (first_name, last_name)."""
    parts = (name or "").strip().split(" ", 1)
    first = parts[0] if parts else ""
    last = parts[1] if len(parts) > 1 else ""
    return first, last


def _get_person(nm, name, extra=None):
    """Get/create a Person keyed by nm#######; enrich from scraped profile data."""
    if not nm:
        return None
    extra = extra or {}
    first, last = _split_name(name)
    first = extra.get("first_name") or first
    last = extra.get("last_name") or last
    person, created = Person.objects.get_or_create(
        imdb_person_id=nm,
        defaults={"first_name": first or nm, "last_name": last},
    )
    dirty = set()
    if name and not created:
        new_first, new_last = _split_name(name)
        if extra.get("first_name"):
            new_first = extra["first_name"]
        if extra.get("last_name"):
            new_last = extra["last_name"]
        if (new_first, new_last) != (person.first_name, person.last_name) \
                and (new_first or new_last):
            person.first_name, person.last_name = new_first, new_last
            dirty.update(["first_name", "last_name"])
    if extra.get("original_name") and not person.original_name:
        person.original_name = extra["original_name"][:255]
        dirty.add("original_name")
    if extra.get("bio") and not person.bio:
        person.bio = extra["bio"]
        dirty.add("bio")
    if extra.get("profile_image_url") and not person.profile_image_url:
        person.profile_image_url = extra["profile_image_url"][:500]
        dirty.add("profile_image_url")
    roles = set(person.roles or [])
    for r in (extra.get("roles") or []):
        roles.add(r)
    if roles != set(person.roles or []):
        person.roles = sorted(roles)
        dirty.add("roles")
    if dirty:
        person.save(update_fields=sorted(dirty) + ["updated_at"])
    return person


def _link_drive(file_path):
    norm = os.path.normcase(os.path.abspath(file_path))
    for drive in HardDrive.objects.exclude(mount_path=""):
        mount = os.path.normcase(os.path.abspath(os.path.expanduser(drive.mount_path)))
        # A drive root ("E:\\") already ends with the separator.
        if norm == mount or norm.startswith(os.path.join(mount, "")):
            return drive
    return None


def _add_credits(item, details):
    """Write director/creator/writer/actor Credit rows (+ character names) and keep
    Person.roles in sync. Idempotent: existing rows are updated, not duplicated."""
    order = 0
    for role_key, role in (("directors", "director"), ("creators", "creator"),
                           ("writers", "writer"), ("stars", "actor")):
        for p in details.get(role_key) or []:
            person = _get_person(p.get("nm"), p.get("name"), extra=p)
            if not person:
                continue
            characters = [c for c in (p.get("characters") or []) if c]
            credit_defaults = {"order": order}
            # get_or_create with unique(media,person,role,character_name):
            char = characters[0] if characters else ""
            credit, created = Credit.objects.get_or_create(
                media_item=item, person=person, role=role,
                character_name=char[:255], defaults=credit_defaults,
            )
            if not created and characters and not credit.character_name:
                credit.character_name = char[:255]
                credit.save(update_fields=["character_name", "updated_at"])
            roles = set(person.roles or [])
            if role not in roles:
                roles.add(role)
                person.roles = sorted(roles)
                person.save(update_fields=["roles", "updated_at"])
            order += 1


def _resolve_genre(entry):
    """Find or create the Genre row for one scraped genre dict.

    Matches by IMDb id first, then by name. A real id set by the user is never
    overwritten.
    """
    name = (entry.get("name") or "").strip()[:100]
    if not name:
        return None
    imdb_gid = entry.get("imdb_genre_id") or None
    genre = None
    if imdb_gid:
        genre = Genre.objects.filter(imdb_genre_id=imdb_gid).first()
    if genre is None:
        genre = Genre.objects.filter(name__iexact=name).order_by("pk").first()
        if genre and imdb_gid and (
                not genre.imdb_genre_id
                or is_invented_genre_id(genre.imdb_genre_id)):
            genre.imdb_genre_id = imdb_gid
            genre.save(update_fields=["imdb_genre_id", "updated_at"])
    if genre is None:
        genre = Genre.objects.create(
            name=name, imdb_genre_id=imdb_gid,
            genre_type=entry.get("genre_type") or "main")
    return genre


def _add_franchise_tags(item, details):
    for franchise in details.get("franchises") or []:
        name = (franchise.get("name") or "").strip()[:100]
        if not name:
            continue
        tag = (Tag.objects.filter(name__iexact=name).first()
               or Tag.objects.create(name=name))
        item.tags.add(tag)


def _parents_guide_notes(details):
    """Convert scraped parental-guide categories into the UI's note shape.

    The ParentsGuide tab renders ``parents_guide_notes`` keyed by the IMDb
    category labels ("Sex & Nudity", "Violence & Gore", ...). We store a
    human-readable advisory string per category so existing UI keeps working,
    while the full structured payload lives in ``parents_guide``.
    """
    pg = details.get("parents_guide") or {}
    cats = pg.get("categories") if isinstance(pg, dict) else None
    notes = {}
    if isinstance(cats, dict):
        for key, cat in cats.items():
            if not isinstance(cat, dict):
                continue
            label = cat.get("label") or key
            severity = cat.get("severity") or "None"
            summary = (cat.get("summary") or "").strip()
            notes[label] = f"{severity}. {summary}".strip(". ")[:500]
    return notes


def _imdb_genre_lists(details):
    return {
        "genres": [g["name"] for g in details.get("genres") or []
                   if g.get("genre_type") != "sub" and g.get("name")],
        "interests": list(details.get("interests") or []),
    }


def _apply_details(item, details):
    """Copy verified IMDb metadata onto the item without clobbering user edits.

    Dynamic fields (IMDb rating/vote count, poster, synopsis, parental guide)
    are always refreshed; static fields only fill gaps.
    """
    fields = {
        "media_type": details.get("type") or item.media_type,
        "title_en": details.get("title") or item.title_en,
        "title_original": details.get("title_original") or item.title_original,
        "year": details.get("year") or item.year,
        "end_year": details.get("end_year") or item.end_year,
        "mpa_rating": details.get("mpa_rating") or item.mpa_rating,
        "runtime_minutes": details.get("runtime_minutes") or item.runtime_minutes,
        "aspect_ratio": details.get("aspect_ratio") or item.aspect_ratio,
        "synopsis": details.get("synopsis") or item.synopsis,
        "poster_url": details.get("poster_url") or item.poster_url,
        # Dynamic metrics: refresh whenever IMDb returns fresher values.
        "imdb_rating": details.get("imdb_rating") if details.get("imdb_rating") is not None else item.imdb_rating,
        "imdb_votes": details.get("imdb_votes") if details.get("imdb_votes") is not None else item.imdb_votes,
    }
    if details.get("languages"):
        fields["languages"] = details["languages"]
    if details.get("countries"):
        fields["countries"] = details["countries"]
    if details.get("episode_count") is not None:
        fields["episodes_total"] = details["episode_count"]
    # An empty guide (page missing or blocked) must not erase a stored one.
    if (details.get("parents_guide") or {}).get("categories"):
        fields["parents_guide"] = details["parents_guide"]
        notes = _parents_guide_notes(details)
        if notes:
            # Merge (never clobber) into the UI-facing notes dict.
            merged = dict(item.parents_guide_notes or {})
            for k, v in notes.items():
                if v and not merged.get(k):
                    merged[k] = v
            fields["parents_guide_notes"] = merged

    imdb_genres = _imdb_genre_lists(details)
    if imdb_genres["genres"] or imdb_genres["interests"]:
        fields["imdb_genres"] = imdb_genres
    fields["details_fetched_at"] = timezone.now()

    for key, value in fields.items():
        setattr(item, key, value)
    item.save()

    # Taxonomy: main genres first (so sub-genres can resolve parents later),
    # then M2M link everything to the item.
    main_genres, sub_genres = [], []
    for g in details.get("genres") or []:
        genre = _resolve_genre(g)
        if not genre:
            continue
        (sub_genres if g.get("genre_type") == "sub" else main_genres).append(genre)
    item.genres.add(*main_genres)
    for sub in sub_genres:
        if not sub.parent_genre_id and main_genres:
            # Attach the sub-interest under the first matching main genre when
            # its name shares a word with it (cheap heuristic, never overwrites).
            for mg in main_genres:
                if mg.name.lower().split()[0] in sub.name.lower():
                    sub.parent_genre = mg
                    sub.save(update_fields=["parent_genre", "updated_at"])
                    break
        item.genres.add(sub)


def _attach_file(item, f, episode=None):
    drive = _link_drive(f["file_path"])
    obj, created = MediaFile.objects.get_or_create(
        media_item=item,
        file_path=f["file_path"],
        defaults={
            "hard_drive": drive,
            "episode": episode,
            "file_name": f.get("file_name") or os.path.basename(f["file_path"]),
            "file_size_bytes": f.get("file_size_bytes"),
            "quality": f.get("quality") or "",
            "source": f.get("source") or "",
            "codec": f.get("codec") or "",
            "is_multi_part": bool(f.get("is_multi_part")),
            "part_number": f.get("part_number"),
        },
    )
    if not created:
        obj.hard_drive = obj.hard_drive or drive
        if episode is not None:
            obj.episode = episode
        obj.save()
    return obj


def _scanned_files(sel):
    """Every file of a selection, whatever shape it arrived in."""
    files = list(sel.get("files") or [])
    for season in sel.get("seasons") or []:
        for episode in season.get("episodes") or []:
            files += episode.get("files") or []
    if sel.get("file_path") and not files:
        files.append({"file_path": sel["file_path"],
                      "file_size_bytes": sel.get("file_size_bytes")})
    return files


def _write_series(item, sel, details, entry):
    """Placeholder seasons from IMDb, then whatever episode files were scanned."""
    def season_for(number):
        return Season.objects.get_or_create(
            media_item=item, season_number=number,
            defaults={"title": f"Season {number}"},
        )[0]

    for number in details.get("season_numbers") or []:
        if number.isdigit():  # IMDb also lists "unknown"
            season_for(int(number))

    touched = []
    for season_data in sel.get("seasons") or []:
        season = season_for(season_data["season"])
        touched.append(season)
        for ep_data in season_data.get("episodes") or []:
            episode, created = Episode.objects.get_or_create(
                season=season, episode_number=ep_data["episode"],
                defaults={"title": f"Episode {ep_data['episode']}"},
            )
            entry["episodes_created"] += int(created)
            for f in ep_data.get("files") or []:
                _attach_file(item, f, episode=episode)
                entry["files_created"] += 1
    if not sel.get("seasons"):
        for f in _scanned_files(sel):
            _attach_file(item, f)
            entry["files_created"] += 1

    # Only when episodes changed: with none, the rollup would reset a watch
    # status the user set by hand.
    if touched:
        for season in touched:
            recompute_season(season)
        recompute_series(item)


def _write_selection(sel, details, entry):
    imdb_id = entry["imdb_id"]
    kind = details.get("type") or "movie"
    if sel.get("kind") and sel["kind"] != kind:
        entry["warnings"].append(
            f"scanned as '{sel['kind']}' but IMDb says '{kind}'; using IMDb type")

    item, created = MediaItem.objects.get_or_create(
        imdb_id=imdb_id,
        defaults={"title_en": sel.get("title_guess") or details.get("title") or imdb_id,
                  "media_type": kind},
    )
    _apply_details(item, details)
    _add_franchise_tags(item, details)
    _add_credits(item, details)
    entry.update(item_id=item.id, item_created=created,
                 title=item.title_en, year=item.year)

    if kind == "movie":
        files = _scanned_files(sel)
        for f in files:
            _attach_file(item, f)
            entry["files_created"] += 1
        if not files:
            entry["warnings"].append("no files attached")
    else:
        _write_series(item, sel, details, entry)


def _new_entry(imdb_id):
    return {"imdb_id": imdb_id, "status": "ok", "error_code": None, "item_id": None,
            "item_created": False, "blocked": False, "files_created": 0,
            "episodes_created": 0, "warnings": []}


def ingest_selections(selections, aws_waf_token=None, user_agent=None):
    """Process verified selections. Returns a per-selection result list.

    Each result has ``status`` "ok", "error" or "skipped"; failures also have
    ``error`` and ``error_code``. ``blocked`` marks the result during which
    IMDb started rejecting requests.
    """
    if aws_waf_token is not None or user_agent is not None:
        adapter.set_request_credentials(aws_waf_token, user_agent)

    results = []
    blocked = False
    for sel in selections:
        imdb_id = (sel.get("imdb_id") or "").strip()
        entry = _new_entry(imdb_id)
        results.append(entry)

        def fail(code, message, status="error"):
            entry.update(status=status, error_code=code, error=message)

        if not imdb_id:
            fail("bad_request", "missing imdb_id")
            continue
        if blocked:
            fail("imdb_blocked", "Skipped: IMDb blocked an earlier request", "skipped")
            continue

        try:
            details = get_title_details(imdb_id)
        except adapter.ImdbBlockedError as exc:
            blocked = entry["blocked"] = True
            fail("imdb_blocked", str(exc))
            continue
        except (adapter.ImdbScrapeError, OSError, ValueError, KeyError) as exc:
            fail("imdb_error", str(exc))
            continue
        if details is None:
            fail("imdb_not_found", f"IMDb has no title {imdb_id}")
            continue
        if not details.get("title"):
            fail("imdb_error", f"No title found for {imdb_id}; check imdb_data_map.json")
            continue

        entry["warnings"] += details.get("warnings") or []
        if details.get("blocked"):  # title page worked, a later page did not
            blocked = entry["blocked"] = True
        try:
            with transaction.atomic():
                _write_selection(sel, details, entry)
        except Exception as exc:  # noqa: BLE001 - report and go on
            log.exception("Could not save %s", imdb_id)
            entry.update(item_id=None, item_created=False,
                         files_created=0, episodes_created=0)
            fail("write_failed", str(exc))
    return results
