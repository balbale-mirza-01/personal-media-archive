"""Persian and English subtitles kept as separate files beside a video.

Tracks built into a video are not read. The language comes from the file's
name, or else from its text. The user's own ticks always win.
"""
import codecs
import os
import re

from . import library_scan
from .models import MediaFile

LANGUAGES = ("fa", "en")
EXTENSIONS = {".srt", ".ass", ".ssa", ".sub", ".idx", ".vtt", ".sup", ".smi"}
READ_LIMIT = 64 * 1024

# A folder without videos whose name has one of these holds subtitles.
_FOLDER_HINTS = ("sub", "زیرنویس", "farsi", "persian", "english")
_NAME_LANG = {"fa": "fa", "fas": "fa", "per": "fa", "persian": "fa", "farsi": "fa",
              "en": "en", "eng": "en", "english": "en"}
# Words that may come after the language: "Film.en.forced.srt".
_AFTER_LANG = {"forced", "sdh", "cc", "hi", "sub", "subs", "subtitle", "subtitles",
               "srt", "full"}
_ENGLISH_WORDS = {"the", "you", "and", "that", "what", "this", "have", "with", "your",
                  "it's", "don't", "i'm", "was", "are", "not"}
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d\d(?!\d)")
_TAGS = re.compile(r"<[^>]*>|\{[^}]*\}")


def follows(stem, video_stem):
    """True when a file named ``stem`` belongs to the video ``video_stem``."""
    stem, video_stem = stem.casefold(), video_stem.casefold()
    return stem == video_stem or (
        stem.startswith(video_stem) and stem[len(video_stem)] in "._- ")


def available(record):
    """{"fa": bool, "en": bool}: the user's tick, or else what the scan found."""
    found = {lang for entry in record.subtitle_files or [] for lang in entry["langs"]}
    ticks = record.subtitle_ticks or {}
    return {lang: ticks.get(lang, lang in found) for lang in LANGUAGES}


# ---------------------------------------------------------------- language

def _words(text):
    return [w for w in re.split(r"[._\- \[\]()]+", text.casefold()) if w]


def name_language(stem, video_stem=None):
    """"fa", "en" or None, from a subtitle file's name."""
    # Only what follows the title counts: "Persian Lessons" is an English film.
    if video_stem and follows(stem, video_stem):
        tail = stem[len(video_stem):]
    else:
        years = list(_YEAR.finditer(stem))
        tail = stem[years[-1].end():] if years else stem
    words = _words(tail)
    for word in reversed(words):
        if word in _AFTER_LANG or word.isdigit():
            continue
        if word in _NAME_LANG:
            return _NAME_LANG[word]
        break
    if "farsi" in words or "persian" in words:
        return "fa"
    return None


def _decode(data):
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", "ignore")
    if b"\x00" in data:  # pictures, not text
        return ""
    try:
        # The last character may be cut off by the read limit.
        return codecs.getincrementaldecoder("utf-8-sig")().decode(data, final=False)
    except UnicodeDecodeError:
        return data.decode("cp1256", "replace")  # older Persian files


def text_language(data):
    """"fa", "en" or None, from the start of a subtitle file."""
    text = _TAGS.sub(" ", _decode(data))
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return None
    arabic_script = sum("\u0600" <= c <= "\u06ff" for c in letters)
    if arabic_script * 2 > len(letters):
        # Arabic is written in the same script but has none of these letters.
        persian = sum(c in "پچژگ" for c in letters)
        return "fa" if persian >= 3 and persian * 200 >= len(letters) else None
    words = re.findall(r"[a-z]+(?:'[a-z]+)?", text.casefold())
    if len(words) >= 10 and sum(w in _ENGLISH_WORDS for w in words) * 100 >= len(words) * 8:
        return "en"
    return None


def _index_languages(data):
    """The languages listed in a VobSub ".idx" file."""
    found = re.findall(r"^id:\s*([a-z]{2,3})\b", _decode(data).casefold(), re.MULTILINE)
    return sorted({_NAME_LANG[code] for code in found if code in _NAME_LANG})


def _read(disk, path):
    full = os.path.join(disk.root, *path.split("/"))
    try:
        with open(library_scan._long(full), "rb") as handle:
            return handle.read(READ_LIMIT)
    except OSError:
        return None


def _languages(disk, sub, video_stem):
    stem, ext = os.path.splitext(sub.path.split("/")[-1])
    if ext.lower() == ".idx":
        data = _read(disk, sub.path)
        listed = _index_languages(data) if data else []
        if listed:
            return listed
    found = name_language(stem, video_stem)
    for folder in reversed(sub.inner):  # "Subs/English/1.srt"
        if found:
            break
        words = _words(folder)
        found = ("fa" if "farsi" in words or "persian" in words
                 else "en" if "english" in words else None)
    if not found:
        data = _read(disk, sub.path)
        found = text_language(data) if data else None
    return [found] if found else []


# ---------------------------------------------------------------- which video

class _Subtitle:
    def __init__(self, path, video_folders):
        parts = path.split("/")
        self.path = path
        self.base = parts[:-1]  # the folder whose videos it serves
        self.inner = []  # subtitle folders between that one and the file
        for i in range(1, len(parts) - 1):
            folder = "/".join(parts[:i + 1]).casefold()
            if folder not in video_folders and any(
                    hint in parts[i].casefold() for hint in _FOLDER_HINTS):
                self.base, self.inner = parts[:i], parts[i:-1]
                break


def _numbers(name, folders=()):
    season, first, last = library_scan.parse_episode(name, list(folders))
    return None if first is None else (season, first, last or first)


def _owners(sub, direct, below):
    """The videos (paths) a subtitle belongs to."""
    base = "/".join(sub.base).casefold()
    videos = direct.get(base) or (below.get(base, []) if len(sub.base) > 1 else [])
    stem = os.path.splitext(sub.path.split("/")[-1])[0]

    def stem_of(video):
        return os.path.splitext(video.split("/")[-1])[0]

    for name in (stem, *reversed(sub.inner)):  # "Subs/<video name>/2_English.srt"
        named = [v for v in videos if follows(name, stem_of(v))]
        if named:
            longest = max(len(stem_of(v)) for v in named)
            return [v for v in named if len(stem_of(v)) == longest]
    if len(sub.base) < 2:  # directly in Movies or Series: only by name
        return []
    if sub.base[0].casefold() == "series":
        # Outside a subtitle folder "E04" or "04 - Name" count as well.
        folders = [] if sub.inner else sub.base[1:]
        wanted = _numbers(stem, folders)
        for folder in reversed(sub.inner):
            wanted = wanted or _numbers(folder)
        if wanted:
            season, first, _last = wanted
            found = []
            for video in videos:
                parts = video.split("/")
                have = _numbers(stem_of(video), parts[1:-1])
                if have and have[1] <= first <= have[2] and (
                        season is None or have[0] is None or season == have[0]):
                    found.append(video)
            return found
    return videos if len(videos) == 1 else []


def find(disk):
    """{casefolded video path: [{"name", "langs"}]} for every video on disk."""
    videos = [f.path for group in disk.groups.values() for f in group.files]
    direct, below = {}, {}
    for video in videos:
        parts = video.casefold().split("/")
        direct.setdefault("/".join(parts[:-1]), []).append(video)
        for end in range(1, len(parts)):
            below.setdefault("/".join(parts[:end]), []).append(video)

    result = {video.casefold(): [] for video in videos}
    paths = sorted(disk.subtitles, key=str.casefold)
    indexes = {p.casefold()[:-4] for p in paths if p.casefold().endswith(".idx")}
    for path in paths:
        low = path.casefold()
        if low.endswith(".sub") and low[:-4] in indexes:
            continue  # the pictures that go with an ".idx"
        sub = _Subtitle(path, below)
        owners = _owners(sub, direct, below)
        if not owners:
            continue
        video_stem = os.path.splitext(owners[0].split("/")[-1])[0]
        langs = _languages(disk, sub, video_stem)
        for video in owners:
            folder = video.rsplit("/", 1)[0] + "/"
            name = path[len(folder):] if low.startswith(folder.casefold()) else path
            result[video.casefold()].append({"name": name, "langs": langs})
    return result


def _unread_beside(disk, path):
    """True when a subtitle folder that may serve this video could not be read."""
    parts = path.casefold().split("/")[:-1]
    for unread in disk.unreadable:
        other = unread.split("/")
        common = 0
        while common < min(len(parts), len(other)) and parts[common] == other[common]:
            common += 1
        if common and common < len(other) and any(
                hint in other[common] for hint in _FOLDER_HINTS):
            return True
    return False


def update(drive, disk):
    """Store what is beside each of the drive's videos. Ticks are not touched."""
    found = find(disk)
    for record in MediaFile.objects.filter(hard_drive=drive).exclude(relative_path=""):
        entries = found.get(record.relative_path.casefold())
        # A file that is gone, or a folder that was not read, keeps what it had.
        if entries is None or _unread_beside(disk, record.relative_path):
            continue
        if entries != record.subtitle_files:
            record.subtitle_files = entries
            record.save(update_fields=["subtitle_files", "updated_at"])


def refresh(drive):
    """Read the drive again, after files on it were renamed or moved."""
    update(drive, library_scan.read_disk(library_scan.library_path(drive)))
