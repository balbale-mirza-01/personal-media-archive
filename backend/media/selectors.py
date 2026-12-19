"""Bottom-up rating / watch-status rollups for Episodes -> Seasons -> Series.

Call these after any episode/season mutation. Mirrors the frontend
`seriesProgress()` semantics so Phase-7 parity is preserved.

Episode 0 is IMDb's un-aired entry (for example Game of Thrones season 1).
It is kept, but there is no file to expect for it, so it is left out of every
count, of watched progress and of rating averages.
"""

from .models import Episode, MediaItem, Season

UNAIRED_EPISODE = 0


def recompute_season(season: Season) -> Season:
    eps = season.episodes.exclude(episode_number=UNAIRED_EPISODE)
    count = eps.count()
    ratings = list(eps.values_list("imdb_rating", flat=True))
    ratings = [r for r in ratings if r is not None]
    personal = [p for p in eps.values_list("personal_rating", flat=True) if p is not None]

    source = ratings or personal
    season.episode_count = count
    season.avg_imdb_rating = round(sum(source) / len(source), 2) if source else None
    season.watched_count = eps.filter(watch_status="watched").count()
    season.save(update_fields=["episode_count", "avg_imdb_rating", "watched_count", "updated_at"])
    return season


def recompute_series(item: MediaItem, derive_status: bool = True) -> MediaItem:
    """Roll season data up to the series watch status.

    The series ``imdb_rating`` is IMDb's own figure and is never replaced by an
    average of episode ratings (the season averages hold those).

    ``derive_status=False`` leaves the series watch status alone. Use it when
    episodes were only added: with none watched, the rollup would otherwise
    reset a status the user set by hand.
    """
    seasons = item.seasons.all()
    total_eps = sum(s.episode_count for s in seasons)
    watched_eps = sum(s.watched_count for s in seasons)

    # Bottom-up watch status: none -> unwatched, all -> watched, some -> watching
    if total_eps == 0 or watched_eps == 0:
        derived = "unwatched"
    elif watched_eps >= total_eps:
        derived = "watched"
    else:
        derived = "watching"
    # Never downgrade a manually-dropped/on-hold series automatically
    if derive_status and item.watch_status not in ("dropped", "on_hold"):
        item.watch_status = derived
    item.save(update_fields=["watch_status", "updated_at"])
    return item


def touch_chain(episode: Episode) -> None:
    season = recompute_season(episode.season)
    recompute_series(season.media_item)
