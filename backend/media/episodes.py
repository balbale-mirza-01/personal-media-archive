"""M7: tying series files to episodes. No IMDb requests are made here.

A file carries the season and episode numbers read from its name. Once its
title and season are known it is tied to the episode with those numbers. A
season whose list was never fetched gets "Episode N" rows for the user's
files; a later fetch names them and adds the rest. A fetched season is IMDb's
list, so nothing is added to it: a number it lacks leaves the file unassigned.
A choice made by hand is kept in the file's numbers (none for "not an
episode"), and ``episode_by_hand`` stops a scan reading them from the name.
"""
from django.db import transaction

from .models import Episode, MediaFile, MediaItem, Season
from .selectors import UNAIRED_EPISODE, recompute_season, recompute_series

# A file covers at most this many episodes; a wider range is a misread name.
MAX_SPAN = 10


class AssignError(Exception):
    pass


def span(first, last):
    """The episode numbers one file holds."""
    if last is None or not first < last < first + MAX_SPAN:
        last = first
    return range(first, last + 1)


def keys_of(file):
    """(season number, episode number) pairs the file covers."""
    if file.season_number is None or file.episode_number is None:
        return set()
    return {(file.season_number, n)
            for n in span(file.episode_number, file.last_episode_number)}


def _rows(season, numbers, fetched_only):
    """The season's episodes for ``numbers``; returns (first found, created)."""
    have = {e.episode_number: e
            for e in Episode.objects.filter(season=season, episode_number__in=numbers)}
    created = 0
    if not fetched_only:
        for n in numbers:
            if n not in have and n != UNAIRED_EPISODE:
                have[n] = Episode.objects.create(
                    season=season, episode_number=n, title=f"Episode {n}")
                created += 1
    return next((have[n] for n in numbers if n in have), None), created


def _recount(item, seasons):
    for season in seasons:
        recompute_season(season)
    # A fresh row: ``item`` may hold prefetched, now outdated, season counts.
    fresh = MediaItem.objects.get(pk=item.pk)
    # With nothing watched, a series status set by hand is left alone.
    recompute_series(fresh, derive_status=any(
        s.watched_count for s in Season.objects.filter(media_item=fresh)))
    item.watch_status = fresh.watch_status


@transaction.atomic
def link_series(item):
    """Tie the title's unassigned files to episodes. Returns how many were tied."""
    if item is None or item.media_type != "series":
        return 0
    # A file the user said is no episode has no numbers, so is not picked up.
    files = list(MediaFile.objects.filter(media_item=item, episode=None)
                 .exclude(episode_number=None))
    if not files:
        return 0
    seasons = {s.season_number: s for s in Season.objects.filter(media_item=item)}
    tied, grown = 0, {}
    for file in files:
        number = file.season_number
        # "E05" with no season folder: clear only if there is a single season.
        if number is None and len(seasons) == 1:
            number = next(iter(seasons))
        season = seasons.get(number)
        if season is None:
            continue
        episode, created = _rows(
            season, span(file.episode_number, file.last_episode_number),
            fetched_only=season.episodes_synced_at is not None)
        if created:
            grown[season.pk] = season
        if episode is None:
            continue
        file.season_number, file.episode = number, episode
        file.save(update_fields=["season_number", "episode", "updated_at"])
        tied += 1
    if grown:
        _recount(item, grown.values())
    return tied


def covered_keys(files):
    """What these files occupy, by their numbers and by their episode."""
    keys = set()
    for file in files:
        keys |= keys_of(file)
        if file.episode:
            keys.add((file.episode.season.season_number, file.episode.episode_number))
    return keys


def prune(item, keys):
    """Remove "Episode N" rows that a file had needed and nothing uses now."""
    if item is None or not keys:
        return
    used = covered_keys(MediaFile.objects.filter(media_item=item)
                        .select_related("episode__season"))
    touched = {}
    for number, n in keys - used:
        for episode in Episode.objects.filter(
                season__media_item=item, season__season_number=number,
                season__episodes_synced_at=None, episode_number=n, title=f"Episode {n}",
                imdb_id="", watch_status="unwatched", personal_rating=None,
                files=None).select_related("season"):
            touched[episode.season_id] = episode.season
            episode.delete()
    if touched:
        _recount(item, touched.values())


@transaction.atomic
def assign(file, season, first, last=None):
    """Tie one file to the episodes the user chose."""
    item = file.media_item
    if first < 0 or (last is not None and not first <= last < first + MAX_SPAN):
        raise AssignError(
            f"Give an episode number, and a last one at most {MAX_SPAN - 1} higher.")
    numbers = span(first, last)
    fetched = season.episodes_synced_at is not None
    if fetched or first == UNAIRED_EPISODE:
        have = set(season.episodes.values_list("episode_number", flat=True))
        lacking = [n for n in numbers if n not in have]
        if lacking:
            raise AssignError(
                f"Season {season.season_number} has no episode {lacking[0]}.")
    old = covered_keys([file])
    episode, created = _rows(season, numbers, fetched_only=fetched)
    file.season_number, file.episode_number = season.season_number, first
    file.last_episode_number = numbers[-1] if numbers[-1] != first else None
    file.episode, file.episode_by_hand = episode, True
    file.save()
    prune(item, old)
    if created:
        _recount(item, [season])


@transaction.atomic
def unassign(file):
    """The user says this file is no episode; it stays that way."""
    old = covered_keys([file])
    file.season_number = file.episode_number = file.last_episode_number = None
    file.episode, file.episode_by_hand = None, True
    file.save()
    prune(file.media_item, old)
