"""The app's doorway to IMDb: a thin layer over ``media.imdb.adapter``."""
from .imdb import adapter


def search_titles(query, year=None, media_type=None):
    """Candidates for a title search (no token needed)."""
    return adapter.scrape_find(query, year, media_type)


def get_title_details(imdb_id):
    """Everything about one title except its episodes, or None if unknown."""
    return adapter.scrape_title_details(imdb_id, with_episodes=False)
