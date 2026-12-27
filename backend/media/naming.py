"""M8: the standard folder names. Pure text, no disk and no database writes.

Movie:  ``<title> (<year>) [<mpa>,<rating>,<genres>] <tt id>``
Series: ``<title> (<years>) [<mpa>,<rating>,<genres>] <tt id>`` with ``S01``...
"""
import re

NOT_RATED = {"notrated", "unrated", "nr"}

_STANDARD = re.compile(
    r"^.+ \((?P<years>\d{4}(?:-(?:\d{4})?)?)\) "
    r"\[[^\[\],]*,(?:\d{1,2}(?:\.\d)?)?(?:,[^\[\]]+)?\] (?P<id>tt\d{7,10})$")


def clean(text):
    """``text`` as it may appear in a Windows name."""
    text = str(text or "").replace(":", " -")
    text = re.sub(r"[/\\|]", "-", text)
    text = re.sub(r'[?*<>"\x00-\x1f]', "", text)
    return re.sub(r"\s+", " ", text).strip().rstrip(". ")


def title_text(item):
    # The drive scan skips names starting with "." or "$".
    return clean(item.title_en).lstrip(".$ ")


def has_title(item):
    return bool(title_text(item))


def is_standard(name, kind, imdb_id):
    """D4: the right shape and this title's id, whatever rating and genres."""
    match = _STANDARD.match(name)
    if not match or match["id"] != imdb_id:
        return False
    return kind == "series" or "-" not in match["years"]


def years(item):
    if item.media_type != "series":
        return f"({item.year})"
    if item.end_year is None:
        return f"({item.year}-)"
    if item.end_year == item.year:
        return f"({item.year})"
    return f"({item.year}-{item.end_year})"


def genre_names(item):
    """(names in IMDb's order, the ones that are main genres).

    Interests first, as IMDb lists them, then any genre not among them.
    """
    stored = item.imdb_genres or {}
    main = {str(g).casefold() for g in stored.get("genres") or []}
    names, seen = [], set()
    for name in [*(stored.get("interests") or []), *(stored.get("genres") or [])]:
        text = clean(name).replace(",", "")
        if text and text.casefold() not in seen:
            seen.add(text.casefold())
            names.append(text)
    return names, main


def build(item, names):
    mpa = clean(item.mpa_rating).replace("-", "").replace(" ", "")
    if mpa.casefold() in NOT_RATED:
        mpa = ""
    rating = f"{float(item.imdb_rating):.1f}" if item.imdb_rating else ""
    bracket = ",".join([mpa.replace(",", ""), rating, *names])
    return f"{title_text(item)} {years(item)} [{bracket}] {item.imdb_id}"


def fitting(item, fits):
    """The name with as many interests as ``fits(name)`` allows.

    Returns (name, dropped interests); name is None when even the shortest
    one does not fit.
    """
    names, main = genre_names(item)
    dropped = []
    while True:
        name = build(item, names)
        if fits(name):
            return name, dropped
        extra = [i for i, n in enumerate(names) if n.casefold() not in main]
        if not extra:
            return None, dropped
        dropped.insert(0, names.pop(extra[-1]))
