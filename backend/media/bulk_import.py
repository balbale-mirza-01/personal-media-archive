"""Excel/CSV/clipboard rows -> MediaItems.

A cell that cannot be used is left out and reported; the rest of its row is
saved. An empty cell never erases a stored value.
"""
import math
import re

from .filename_parser import is_local_id, normalize_imdb_id
from .models import (
    Genre, HardDrive, MediaFile, MediaItem, Tag, Watchlist, WatchlistEntry,
)

_THOUSANDS = re.compile(r"^\d{1,3}(,\d{3})+$")
_TYPES = {"movie": "movie", "film": "movie", "feature": "movie", "tvmovie": "movie",
          "series": "series", "tvseries": "series", "miniseries": "series",
          "tvminiseries": "series"}


class BadCell(ValueError):
    pass


def _text(value):
    return "" if value is None else str(value).strip()


def _whole(low, high):
    def read(value):
        text = _text(value)
        if _THOUSANDS.match(text):
            text = text.replace(",", "")
        try:
            number = float(text)
        except ValueError:
            raise BadCell("not a number") from None
        if not number.is_integer() or not low <= number <= high:
            raise BadCell(f"must be a whole number from {low} to {high}")
        return int(number)
    return read


def _rating(value):
    try:
        number = float(_text(value))
    except ValueError:
        raise BadCell("not a number (use a point, as in 8.5)") from None
    if not math.isfinite(number) or not 0 <= number <= 10:
        raise BadCell("must be from 0 to 10")
    return number


def _short(limit):
    def read(value):
        text = _text(value)
        if len(text) > limit:
            raise BadCell(f"longer than {limit} characters")
        return text
    return read


def _names(value):
    """A list, or text separated by ";" (or "," when there is no ";")."""
    if not isinstance(value, list):
        text = _text(value)
        value = text.split(";" if ";" in text else ",")
    return [name for name in map(_text, value) if name]


def _choice(choices):
    def read(value):
        key = re.sub(r"[\s-]+", "_", _text(value).casefold())
        if key not in choices:
            raise BadCell("must be one of " + ", ".join(choices))
        return key
    return read


def _type(value):
    key = re.sub(r"[\s_-]+", "", _text(value).casefold())
    if key not in _TYPES:
        raise BadCell("must be movie or series")
    return _TYPES[key]


def _imdb_id(value):
    text = _text(value)
    if is_local_id(text):
        return text.lower()
    found = normalize_imdb_id(text)
    if not found:
        raise BadCell("not an IMDb id")
    return found


# Model field -> (the keys a row may use, how its cell is read).
CELLS = {
    "imdb_id": (("imdb_id",), _imdb_id),
    "title_en": (("title_en", "title_english"), _short(300)),
    "title_original": (("title_original",), _short(300)),
    "media_type": (("media_type", "type"), _type),
    "year": (("year", "release_year"), _whole(1870, 2100)),
    "end_year": (("end_year",), _whole(1870, 2100)),
    "runtime_minutes": (("runtime_minutes", "runtime"), _whole(1, 100000)),
    "imdb_rating": (("imdb_rating",), _rating),
    "imdb_votes": (("imdb_votes",), _whole(0, 10**9)),
    "personal_rating": (("personal_rating",), _rating),
    "mpa_rating": (("mpa_rating",), _short(20)),
    "aspect_ratio": (("aspect_ratio",), _short(20)),
    "languages": (("languages",), _names),
    "countries": (("countries",), _names),
    "synopsis": (("synopsis", "plot_summary"), _text),
    "watch_status": (("watch_status",),
                     _choice([c for c, _ in MediaItem.WATCH_STATUS_CHOICES])),
    "notes": (("notes",), _text),
}


def read_row(row):
    """(values by model field, messages about the cells that were left out)."""
    values, warnings = {}, []
    for field, (keys, read) in CELLS.items():
        key = next((k for k in keys if row.get(k) not in (None, "", [])
                    and _text(row.get(k))), None)
        if key is None:
            continue
        try:
            value = read(row[key])
        except BadCell as exc:
            shown = _text(row[key])[:40]
            warnings.append(f'{keys[-1]} "{shown}" skipped: {exc}')
            continue
        # 0 is how the app stores "not rated by me".
        if value not in ("", []) and not (field == "personal_rating" and value == 0):
            values[field] = value
    return values, warnings


def next_local_id(model=MediaItem, field="imdb_id"):
    """The next free "local-N" stand-in for a missing IMDb id."""
    used = [int(i[6:]) for i in model.objects.filter(
        **{f"{field}__startswith": "local-"}).values_list(field, flat=True) if is_local_id(i)]
    return f"local-{max(used, default=0) + 1}"


def _duplicate(values, mode):
    """The stored title this row is about, or None."""
    imdb_id, title = values.get("imdb_id", ""), values.get("title_en")
    if imdb_id:
        found = MediaItem.objects.filter(imdb_id=imdb_id).first()
        # A local id means something only beside its title.
        if found and (not is_local_id(imdb_id)
                      or (mode != "create" and (not title or found.title_en.casefold()
                                                == title.casefold()))):
            return found
    if not title:
        return None
    found = MediaItem.objects.filter(title_en__iexact=title, year=values.get("year")).first()
    # Two different IMDb ids are two different titles.
    if found and imdb_id and not is_local_id(imdb_id) and mode == "create":
        return None
    return found


def import_row(row, mode):
    """Save one row. Returns ("created" | "updated" | "skipped", messages)."""
    values, warnings = read_row(row)
    imdb_id = values.get("imdb_id", "")
    if not values.get("title_en") and not imdb_id:
        raise ValueError("; ".join(warnings) or "A title or an IMDb id is required")

    item = _duplicate(values, mode)
    if item and mode == "skip" and row.get("skip_duplicates", True):
        return "skipped", []
    if item and mode == "create":
        if imdb_id and not is_local_id(imdb_id) and item.imdb_id == imdb_id:
            raise ValueError(f"A title with IMDb id {imdb_id} already exists")
        item = None  # "create anyway"

    outcome = "updated" if item else "created"
    values.pop("imdb_id", None)
    if item is None:
        if not imdb_id or is_local_id(imdb_id):
            imdb_id = next_local_id()
        item = MediaItem(imdb_id=imdb_id, title_en=values.get("title_en") or imdb_id)
    elif imdb_id and not is_local_id(imdb_id) and item.imdb_id != imdb_id:
        if is_local_id(item.imdb_id):
            item.imdb_id = imdb_id
        else:
            warnings.append(f"Matched by title and year; the stored IMDb id "
                            f"{item.imdb_id} was kept, not {imdb_id}")

    for name, value in values.items():
        setattr(item, name, value)
    item.save()
    _link(item, row)
    _watchlists(item, row, warnings)
    return outcome, warnings


# What the three lists were called in files exported before lists had names.
_OLD_LISTS = {"with_wife": "With Wife", "family_with_kids": "Family With Kids",
              "family": "Family With Kids"}


def _watchlists(item, row, warnings):
    """Put the title on the named lists (made if new). "none" takes it off all."""
    names = _names(row.get("watchlists") or row.get("watchlist_context"))
    if [n.casefold() for n in names] == ["none"]:
        item.watchlist_entries.all().delete()
        return
    for name in names:
        name = " ".join(_OLD_LISTS.get(name.casefold(), name).split())
        if name.casefold() == "none":
            continue
        if len(name) > 60 or ";" in name or "," in name:
            warnings.append(f'watchlist "{name[:40]}" skipped: not a usable name')
            continue
        found = next((w for w in Watchlist.objects.all()
                      if w.name.casefold() == name.casefold()), None)
        WatchlistEntry.objects.get_or_create(
            media_item=item, watchlist=found or Watchlist.objects.create(name=name))


def _link(item, row):
    """Genres, tags and a file path, added to what the title already has."""
    for name in _names(row.get("genres")):
        genre = (Genre.objects.filter(name__iexact=name).first()
                 or Genre.objects.create(name=name, imdb_genre_id=None))
        item.genres.add(genre)
    for name in _names(row.get("tags")):
        tag = Tag.objects.filter(name__iexact=name).first() or Tag.objects.create(name=name)
        item.tags.add(tag)
    path = _text(row.get("file_path"))
    if path:
        drive = HardDrive.objects.filter(label=_text(row.get("hard_drive_label"))).first()
        MediaFile.objects.update_or_create(
            media_item=item, file_path=path,
            defaults={"file_name": path.replace("\\", "/").split("/")[-1],
                      "hard_drive": drive})
