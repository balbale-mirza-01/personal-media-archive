"""Match scanned folders to IMDb ids (M5). Needs no token.

Works from the stored folder and file names, so the drive need not be
connected, and touches nothing on disk. A ``MediaFolder`` that is "new" is
waiting; matching it makes it "matched", "review", "not_found" or, when the
title is already in the database, "linked". Each folder is saved on its own,
so a run can stop anywhere and continue later.
"""
import logging
import os
import re

from django.db import transaction
from django.db.models import Q

from .episodes import link_series
from .filename_parser import normalize_imdb_id
from .imdb import adapter
from .imdb_client import search_titles
from .library_scan import parse_name
from .models import MediaFolder, MediaItem

log = logging.getLogger(__name__)

CHUNK = 5  # folders per request
MAX_FAILURES = 3  # searches failing in a row: IMDb or the network is down
MAX_CANDIDATES = 8


class MatchError(Exception):
    pass


# ---------------------------------------------------------------- the rule

def title_key(title):
    """A title without case, accents or punctuation."""
    text = re.sub(r"['’‘`]", "", title or "")  # "America's" is "Americas"
    return adapter.imdb_find._normalize(text)


def qualifies(candidate, title, year, kind):
    """True when a search result is safe to accept without review.

    Same title and type. A film also needs the year, within 1. A series does
    not (its folder often has none), but a year that is there must agree.
    """
    key = title_key(title)
    if not key or title_key(candidate["title"]) != key or candidate["media_type"] != kind:
        return False
    if year is None:
        return kind == "series"
    return bool(candidate["year"]) and abs(candidate["year"] - year) <= 1


def _search(title, year, kind):
    """Results of the plain title and of "title year", by id.

    Both are asked: the search stops at the first good hit, which could hide
    a second title with the same name.
    """
    found = {}
    for wanted in dict.fromkeys((None, year)):
        for row in search_titles(title, wanted, kind):
            old = found.get(row["imdb_id"])
            if not old or row["approx_match_score"] > old["approx_match_score"]:
                found[row["imdb_id"]] = row
    return found


def _file_guess(folder):
    """(title, year) from the video file name, or None if it cannot speak
    for the folder. A film folder with several videos may hold several films.
    """
    files = list(folder.files.all())
    if not files or (folder.kind == "movie" and len(files) > 1
                     and not all(f.is_multi_part for f in files)):
        return None
    first = min(files, key=lambda f: f.relative_path.casefold())
    title, year, _ = parse_name(os.path.splitext(first.file_name)[0])
    return (title, year) if title else None


def guesses(folder):
    """What to search for, in order: the folder name, then the file name."""
    result = [(folder.parsed_title, folder.parsed_year)]
    from_file = _file_guess(folder)
    if from_file and from_file != result[0]:
        result.append(from_file)
    return result


def name_id(folder):
    return parse_name(folder.relative_path.rsplit("/", 1)[-1])[2]


def find(folder):
    """(imdb_id or "", candidates) for a folder without an id in its name."""
    everything, sure_of = {}, ""
    other_titles = len({f.media_item_id for f in folder.files.all() if f.media_item_id}) > 1
    for title, year in guesses(folder):
        if folder.parsed_year and year and abs(folder.parsed_year - year) > 1:
            trusted = False  # the folder and the file disagree
        else:
            trusted = not other_titles
        found = _search(title, year or folder.parsed_year, folder.kind)
        everything.update({k: v for k, v in found.items() if k not in everything})
        sure = [c for c in found.values()
                if qualifies(c, title, year or folder.parsed_year, folder.kind)]
        if trusted and len(sure) == 1:
            sure_of = sure[0]["imdb_id"]
            break
    ranked = sorted(everything.values(),
                    key=lambda c: (c["imdb_id"] != sure_of, -c["approx_match_score"]))
    return sure_of, [{
        "imdb_id": c["imdb_id"], "title": c["title"], "year": c["year"],
        "media_type": c["media_type"], "poster_url": c["poster_url"],
        "score": c["approx_match_score"],
    } for c in ranked[:MAX_CANDIDATES]]


# ---------------------------------------------------------------- database

def _set_match(folder, imdb_id):
    """Give the folder its id, and link it if the title is already stored."""
    folder.imdb_id = imdb_id
    folder.last_error = ""
    item = MediaItem.objects.filter(imdb_id=imdb_id).first()
    folder.media_item = item
    folder.state = "linked" if item else "matched"
    folder.save(update_fields=["imdb_id", "last_error", "media_item", "state", "updated_at"])
    if item:
        folder.files.filter(media_item=None).update(media_item=item)
        link_series(item)


def _scope(drive_id):
    folders = MediaFolder.objects.filter(present=True)
    return folders.filter(drive_id=drive_id) if drive_id else folders


def pending(drive_id=None):
    """Folders a run would work on: new ones, and matched ones whose title has
    been added to the database since."""
    known = MediaItem.objects.values("imdb_id")
    return _scope(drive_id).filter(
        Q(state="new") | Q(state="matched", media_item=None, imdb_id__in=known))


def match_one(folder):
    """Match one waiting folder. Returns False if the search failed."""
    imdb_id, candidates, error = "", [], ""
    if folder.state == "matched":
        imdb_id, candidates = folder.imdb_id, folder.candidates
    else:
        imdb_id = name_id(folder)
        if not imdb_id:
            try:
                imdb_id, candidates = find(folder)
            except adapter.ImdbScrapeError as exc:
                error = str(exc)[:500]
            except Exception as exc:  # one odd folder must not block the rest
                log.exception("Matching folder %s failed", folder.pk)
                error = f"Matching failed: {exc}"[:500]
    with transaction.atomic():
        row = MediaFolder.objects.filter(pk=folder.pk).first()
        # Ignored or matched by hand while the search ran: leave it.
        if row is None or row.state != folder.state or row.imdb_id != folder.imdb_id:
            return True
        row.candidates = candidates
        row.last_error = error
        if error:
            row.save(update_fields=["last_error", "updated_at"])
        elif imdb_id:
            row.save(update_fields=["candidates", "updated_at"])
            _set_match(row, imdb_id)
        else:
            row.state = "review" if candidates else "not_found"
            row.save(update_fields=["state", "candidates", "last_error", "updated_at"])
    return not error


def step(after=0, drive_id=None):
    """Match the next few folders with an id above ``after``.

    The caller passes the returned ``cursor`` back, so a folder whose search
    failed is not retried until the next run.
    """
    batch = list(pending(drive_id).filter(pk__gt=after).order_by("pk")
                 .prefetch_related("files")[:CHUNK])
    done, cursor, failures, halted = [], after, 0, ""
    for folder in batch:
        cursor = folder.pk
        ok = match_one(folder)
        done.append(folder.pk)
        failures = 0 if ok else failures + 1
        if failures >= MAX_FAILURES:
            halted = "The IMDb search keeps failing. Check the connection, then try again."
            break
    return {
        "done": done,
        "cursor": cursor,
        "remaining": pending(drive_id).filter(pk__gt=cursor).count(),
        "halted": halted,
    }


# ---------------------------------------------------------------- by hand

def _editable(folder):
    if folder.media_item_id:
        raise MatchError("This folder is already linked to a title.")


@transaction.atomic
def set_id(folder, text):
    """Use the candidate or id the user chose."""
    _editable(folder)
    imdb_id = normalize_imdb_id(str(text or ""))
    if not imdb_id:
        raise MatchError('Type an IMDb id such as "tt0133093", or paste the title\'s address.')
    _set_match(folder, imdb_id)


def ignore(folder):
    _editable(folder)
    folder.state = "ignored"
    folder.last_error = ""
    folder.save(update_fields=["state", "last_error", "updated_at"])


def reset(folder):
    """Back to waiting: restore an ignored folder, or search again."""
    _editable(folder)
    folder.state = "new"
    folder.imdb_id = name_id(folder)
    folder.candidates = []
    folder.last_error = ""
    folder.save(update_fields=["state", "imdb_id", "candidates", "last_error", "updated_at"])
