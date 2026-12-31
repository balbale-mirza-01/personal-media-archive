"""Watchlists filled from several titles at once, or from pasted text.

A pasted line is a title (with or without its year) or an IMDb id. The catalog
is looked at first, then IMDb's search (no token needed). ``match_line`` only
proposes; ``add_rows`` saves what the user confirmed, and makes a placeholder
title for a line that is not in the catalog. No details are fetched here.
"""
import logging
import re

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .filename_parser import normalize_imdb_id
from .library_scan import parse_name
from .match_queue import _search, title_key
from .models import MediaItem, WatchlistEntry
from .serializers import MediaItemSerializer

log = logging.getLogger(__name__)

_ID_OR_LINK = re.compile(
    r"(?:https?://)?(?:www\.|m\.)?(?:imdb\.com/title/)?\btt\d{7,10}\b(?:/\S*)?", re.IGNORECASE)
MAX_OPTIONS = 6


class RowError(Exception):
    pass


def add_items(watchlist, items):
    """Put the titles on the list; a watched one is wanted again."""
    have = set(watchlist.entries.values_list("media_item_id", flat=True))
    added = 0
    for item in items:
        if item.id in have:
            continue
        WatchlistEntry.objects.create(
            watchlist=watchlist, media_item=item, added_at=timezone.now())
        have.add(item.id)
        added += 1
        if item.watch_status == "watched":
            item.watch_status = "unwatched"
            item.save(update_fields=["watch_status", "updated_at"])
    return added


# ---------------------------------------------------------------- matching

def _read(line):
    """(text without the id, title, year, imdb_id) of a line.

    ``title`` and ``year`` are what is left when a year is read off the end.
    """
    imdb_id = normalize_imdb_id(line)
    text = _ID_OR_LINK.sub(" ", line) if imdb_id else line
    text = re.sub(r"\s+", " ", text).strip(" -|,;:\t")
    title, year, _ = parse_name(text) if text else ("", None, "")
    return text, title or text, year, imdb_id


def _near(found, wanted):
    return wanted is None or (bool(found) and abs(found - wanted) <= 1)


def _option(item):
    return {"id": str(item["id"]), "title": item["title_en"], "year": item["year"],
            "media_type": item["media_type"]}


def _in_catalog(text, title, year):
    """Titles of the catalog under this name: the line as typed, else without
    its year. ("Blade Runner 2049" is a title, "Heat 1995" is not.)
    """
    items = list(MediaItem.objects.values(
        "id", "title_en", "title_original", "year", "media_type"))
    for wanted, wanted_year in ((text, None), (title, year)):
        key = title_key(wanted)
        if not key:
            continue
        found = [i for i in items
                 if key in (title_key(i["title_en"]), title_key(i["title_original"]))
                 and _near(i["year"], wanted_year)]
        if found:
            return found
    return []


def _on_imdb(text, title, year):
    """(the only candidate with exactly this title or None, ranked candidates)."""
    everything = {}
    for wanted, wanted_year in dict.fromkeys(((text, None), (title, year))):
        found = _search(wanted, wanted_year, None)
        everything.update({k: v for k, v in found.items() if k not in everything})
        key = title_key(wanted)
        sure = [c for c in found.values()
                if key and title_key(c["title"]) == key and _near(c["year"], wanted_year)]
        if sure:
            break
    ranked = sorted(everything.values(), key=lambda c: -c["approx_match_score"])
    return (sure[0] if len(sure) == 1 else None), ranked[:MAX_OPTIONS]


def _name_by_id(row, imdb_id):
    """A pasted id not in the catalog: ask IMDb's search what it is."""
    try:
        found = _search(imdb_id, None, None).get(imdb_id)
    except Exception as exc:  # noqa: BLE001 - the id alone can be saved
        log.warning("Search failed for %s: %s", imdb_id, exc)
        row["error"] = "IMDb search failed."
        return
    if found:
        row.update(title=found["title"], year=found["year"], media_type=found["media_type"])
        row["candidates"] = [{
            "imdb_id": imdb_id, "title": found["title"], "year": found["year"],
            "media_type": found["media_type"], "item_id": "",
        }]


def match_line(line, search=True):
    text, title, year, imdb_id = _read(line)
    row = {
        "line": line, "title": title or imdb_id, "year": year, "imdb_id": imdb_id,
        "item_id": "", "item_title": "", "media_type": "movie",
        "options": [], "candidates": [], "error": "",
        "typed_title": title, "typed_year": year,
    }

    def take(item):
        row.update(item_id=str(item["id"]), item_title=item["title_en"],
                   media_type=item["media_type"])

    stored = MediaItem.objects.values("id", "title_en", "year", "media_type")
    if imdb_id:
        item = stored.filter(imdb_id=imdb_id).first()
        if item:
            take(item)
        elif search:
            _name_by_id(row, imdb_id)
        return row
    if not text:
        return row
    found = _in_catalog(text, title, year)
    if found:
        row["options"] = [_option(i) for i in found[:MAX_OPTIONS]]
        if len(found) == 1:
            take(found[0])
        return row
    if not search:
        return row
    try:
        sure, ranked = _on_imdb(text, title, year)
    except Exception as exc:  # noqa: BLE001 - the list can be saved without IMDb
        log.warning("Search failed for %r: %s", line, exc)
        row["error"] = "IMDb search failed."
        return row
    ids = [c["imdb_id"] for c in ranked]
    owned = {i["imdb_id"]: i for i in stored.filter(imdb_id__in=ids).values(
        "id", "imdb_id", "title_en", "year", "media_type")}
    row["candidates"] = [{
        "imdb_id": c["imdb_id"], "title": c["title"], "year": c["year"],
        "media_type": c["media_type"],
        "item_id": str(owned[c["imdb_id"]]["id"]) if c["imdb_id"] in owned else "",
    } for c in ranked]
    if sure:
        row.update(imdb_id=sure["imdb_id"], title=sure["title"], year=sure["year"],
                   media_type=sure["media_type"])
        if sure["imdb_id"] in owned:
            take(owned[sure["imdb_id"]])
    return row


# ---------------------------------------------------------------- saving

def _placeholder(row):
    """The title for one confirmed line that names no stored item."""
    imdb_id = str(row.get("imdb_id") or "").strip()
    if imdb_id:
        imdb_id = normalize_imdb_id(imdb_id)
        if not imdb_id:
            raise RowError(f'"{row.get("imdb_id")}" is not an IMDb id.')
        item = MediaItem.objects.filter(imdb_id=imdb_id).first()
        if item:
            return item, False
    title = " ".join(str(row.get("title") or "").split())[:300] or imdb_id
    if not title:
        raise RowError("A line has no title.")
    if not imdb_id:  # the same pasted title twice must not make two
        same = MediaItem.objects.filter(
            title_en__iexact=title, year=row.get("year") or None,
            imdb_id__startswith="local-").first()
        if same:
            return same, False
    data = {
        "title_en": title, "imdb_id": imdb_id,
        "media_type": row.get("media_type") or "movie", "year": row.get("year") or None,
    }
    serializer = MediaItemSerializer(data=data)
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError:
        raise RowError(f'"{title}" could not be added: check its year and type.')
    return serializer.save(), True


@transaction.atomic
def add_rows(watchlist, rows):
    """Add every row's title; all of them or, on an error, none."""
    items, created = [], 0
    for row in rows:
        item_id = str(row.get("item_id") or "")
        if item_id:
            item = MediaItem.objects.filter(pk=item_id).first() if item_id.isdigit() else None
            if not item:
                raise RowError("A matched title no longer exists. Match the list again.")
        else:
            item, new = _placeholder(row)
            created += new
        items.append(item)
    return {"added": add_items(watchlist, items), "created": created}
