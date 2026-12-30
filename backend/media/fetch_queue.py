"""Fetch IMDb details for matched folders (M6). Needs the token.

One call fetches one title: its title page and parental guide, never its
episode lists. All folders matched to that id are then linked, so a title is
fetched once however many folders and drives hold it. Titles already in the
database are only fetched again when the user asks (``fetch_folder``).
"""
import logging

from django.db import transaction

from . import match_queue
from .episodes import covered_keys, link_series, prune
from .filename_parser import has_imdb_id, normalize_imdb_id
from .imdb import adapter
from .imdb_client import get_title_details
from .ingest import _new_entry, _write_selection
from .library_scan import reread_numbers
from .models import MediaFolder, MediaItem

log = logging.getLogger(__name__)

INCOMPLETE = "Incomplete"


class FetchError(Exception):
    """``code``: imdb_blocked, imdb_not_found, imdb_error or write_failed."""

    def __init__(self, message, code="imdb_error"):
        super().__init__(message)
        self.code = code


def pending(drive_id=None):
    """Matched folders that still need their title."""
    folders = MediaFolder.objects.filter(
        present=True, state="matched", media_item=None).exclude(imdb_id="")
    return folders.filter(drive_id=drive_id) if drive_id else folders


def _waiting_for(imdb_id):
    return MediaFolder.objects.filter(imdb_id=imdb_id, state="matched", media_item=None)


def _download(imdb_id):
    try:
        details = get_title_details(imdb_id)
    except adapter.ImdbBlockedError as exc:
        raise FetchError(str(exc), "imdb_blocked") from exc
    except Exception as exc:  # one odd title must not block the rest
        log.warning("Details of %s failed: %s", imdb_id, exc)
        raise FetchError(str(exc)) from exc
    if details is None:
        raise FetchError(f"IMDb has no title {imdb_id}", "imdb_not_found")
    if not details.get("title"):
        raise FetchError(f"No title found for {imdb_id}; check imdb_data_map.json")
    return details


def _fetch(imdb_id, refresh, stand_in=None):
    """Download and store one title. Returns (changed folder ids, result).

    ``stand_in``: a title without an IMDb id that turns out to be ``imdb_id``.
    """
    details = _download(imdb_id)
    blocked = bool(details.get("blocked"))
    incomplete = next(
        (w for w in details.get("warnings") or [] if w.startswith("Incomplete result")), "")
    try:
        with transaction.atomic():
            if stand_in:
                # Only now that IMDb has answered; undone if saving fails.
                stand_in.imdb_id = imdb_id
                stand_in.save(update_fields=["imdb_id", "updated_at"])
            waiting = list(_waiting_for(imdb_id))
            item = MediaItem.objects.filter(imdb_id=imdb_id).first()
            if not waiting and not (refresh and item):
                return [], {"blocked": blocked}  # changed by hand meanwhile
            entry = _new_entry(imdb_id)
            title_guess = waiting[0].parsed_title if waiting else ""
            _write_selection({"title_guess": title_guess}, details, entry)
            item = MediaItem.objects.get(imdb_id=imdb_id)
            for folder in waiting:
                match_queue._set_match(folder, imdb_id)
            link_series(item)  # a refresh may have added seasons
            folders = MediaFolder.objects.filter(media_item=item)
            note = f"{INCOMPLETE}: {incomplete.partition(': ')[2]}"[:500] if incomplete else ""
            folders.update(last_error=note)
            ids = list(folders.values_list("pk", flat=True))
    except Exception as exc:
        log.exception("Could not save %s", imdb_id)
        raise FetchError(f"Could not save {imdb_id}: {exc}", "write_failed") from exc
    return ids, {"blocked": blocked, "title": item.title_en, "incomplete": note}


def _link_stored(imdb_id):
    with transaction.atomic():
        waiting = list(_waiting_for(imdb_id))
        for folder in waiting:
            match_queue._set_match(folder, imdb_id)
    return [f.pk for f in waiting]


def _attempt(folder, refresh):
    """{done, title, blocked, error, code} for one folder's title."""
    result = {"done": [], "title": "", "blocked": False, "error": "", "code": ""}
    imdb_id = folder.imdb_id
    item = MediaItem.objects.filter(imdb_id=imdb_id).first()
    if item and not refresh:  # already stored: link it, fetch nothing
        result.update(done=_link_stored(imdb_id), title=item.title_en)
        return result
    try:
        done, extra = _fetch(imdb_id, refresh)
        result.update(done=done, **extra)
    except FetchError as exc:
        result.update(error=str(exc)[:500], code=exc.code,
                      blocked=exc.code == "imdb_blocked")
        # A block is not the folder's fault; it simply stays queued.
        if not result["blocked"]:
            MediaFolder.objects.filter(pk=folder.pk).update(last_error=result["error"])
            result["done"] = [folder.pk]
    return result


def step(after=0, drive_id=None):
    """Fetch the next title among folders with an id above ``after``."""
    folder = pending(drive_id).filter(pk__gt=after).order_by("pk").first()
    if folder is None:
        return {"done": [], "title": "", "blocked": False, "error": "", "code": "",
                "cursor": after, "remaining": 0}
    result = _attempt(folder, refresh=False)
    # A blocked folder is where the next run starts again.
    cursor = after if result["blocked"] and not result["done"] else folder.pk
    remaining = pending(drive_id).filter(pk__gt=cursor).values("imdb_id").order_by().distinct().count()
    return {**result, "cursor": cursor, "remaining": remaining}


def fetch_folder(folder):
    """One by one. For a linked folder this refreshes its title."""
    if folder.media_item_id:
        if not has_imdb_id(folder.media_item.imdb_id):
            raise match_queue.MatchError(
                "This title has no IMDb id. Add it with the Edit button first.")
        folder.imdb_id = folder.media_item.imdb_id
        return _attempt(folder, refresh=True)
    if folder.state != "matched" or not folder.imdb_id:
        raise match_queue.MatchError("Match this folder to an IMDb id first.")
    return _attempt(folder, refresh=False)


def fetch_item(item, imdb_id=""):
    """Fetch (or refresh) the details of a title that is already in the catalog.

    A title with an IMDb id keeps it. One without takes ``imdb_id``; if another
    title already has that id nothing is fetched and the two are not merged.
    """
    result = {"title": item.title_en, "blocked": False, "error": "", "code": "",
              "incomplete": "", "existing_id": None}
    stand_in = None
    if has_imdb_id(item.imdb_id):
        imdb_id = item.imdb_id
    else:
        imdb_id = normalize_imdb_id(str(imdb_id or ""))
        if not imdb_id:
            raise match_queue.MatchError("Choose a match or type an IMDb id (tt…).")
        other = MediaItem.objects.filter(imdb_id=imdb_id).exclude(pk=item.pk).first()
        if other:
            result.update(code="duplicate", existing_id=str(other.pk),
                          error=f'"{other.title_en}" already has the IMDb id {imdb_id}.')
            return result
        stand_in = item
    try:
        _, extra = _fetch(imdb_id, True, stand_in)
        result.update(extra)
    except FetchError as exc:
        result.update(error=str(exc)[:500], code=exc.code,
                      blocked=exc.code == "imdb_blocked")
    return result


@transaction.atomic
def unlink(folder):
    """A wrong match: back to review. The title stays in the catalog."""
    if not folder.media_item_id:
        raise match_queue.MatchError("This folder is not linked to a title.")
    item = folder.media_item
    files = list(folder.files.filter(media_item=item).select_related("episode__season"))
    used = covered_keys(files)
    for file in files:
        if file.episode_by_hand:  # chosen for the wrong title
            file.episode_by_hand = False
            reread_numbers(file, folder.kind)
        file.media_item, file.episode = None, None
        file.save()
    prune(item, used)
    folder.media_item = None
    folder.state = "review"
    folder.imdb_id = ""
    folder.last_error = ""
    folder.save(update_fields=["media_item", "state", "imdb_id", "last_error", "updated_at"])
