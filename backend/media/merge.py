"""M9: where every file of a title's folders goes when they become one folder.

Pure planning, no disk or database access. Paths inside a source folder are
tuples of names. Nothing is dropped: every file of every source gets a place in
the destination, and a name that is already taken gets " (2)".
"""
import os
from dataclasses import dataclass, field

from .library_scan import (
    OTHER_VIDEO, VIDEO_EXTENSIONS, parse_episode, parse_season_folder)

SUBTITLES = {".srt", ".ass", ".ssa", ".sub", ".idx", ".vtt", ".sup", ".smi"}


class MergeError(Exception):
    pass


@dataclass
class Source:
    path: str  # from the library root; the file itself when loose
    loose: bool = False
    files: list = field(default_factory=list)  # tuples; (file name,) when loose
    dirs: list = field(default_factory=list)  # tuples
    videos: set = field(default_factory=set)  # tuples of the scanned videos

    @property
    def name(self):
        return self.path.rpartition("/")[2]

    def disk_path(self, parts):
        folder = self.path.rpartition("/")[0] if self.loose else self.path
        return "/".join((folder, *parts))


def low(parts):
    return tuple(p.casefold() for p in parts)


def named_season(stem):
    """The season a file's own name gives, never one taken from its folder."""
    season = parse_episode(stem, [])[0]
    return parse_season_folder(stem) if season is None else season


def follows(stem, video_stem):
    """True when a file named ``stem`` belongs to the video ``video_stem``."""
    stem, video_stem = stem.casefold(), video_stem.casefold()
    return stem == video_stem or (
        stem.startswith(video_stem) and stem[len(video_stem)] in "._- ")


def _units(source):
    """[(video or None, [files])]: a video with the files that belong to it."""
    stems = {}  # folder -> [(stem, video)]
    for parts in source.files:
        stem, ext = os.path.splitext(parts[-1])
        if ext.lower() in VIDEO_EXTENSIONS | OTHER_VIDEO:
            stems.setdefault(parts[:-1], []).append((stem, parts))
    units = {parts: [parts] for found in stems.values() for _, parts in found}
    rest = []
    for parts in source.files:
        if parts in units:
            continue
        stem = os.path.splitext(parts[-1])[0]
        owners = [(s, v) for s, v in stems.get(parts[:-1], []) if follows(stem, s)]
        if owners:
            units[max(owners, key=lambda o: len(o[0]))[1]].append(parts)
        else:
            rest.append(parts)
    ordered = sorted(units.items(), key=lambda u: (u[0] not in source.videos, low(u[0])))
    return ordered + [(None, [parts]) for parts in sorted(rest, key=low)]


def _one_season(source):
    """The season when the whole folder is one season, else None."""
    if source.loose:
        return None
    own = parse_season_folder(source.name)
    direct = [v for v in source.videos if len(v) == 1]
    numbered = any(parse_season_folder(d[0]) is not None for d in source.dirs)
    if own is None or not direct or numbered:
        return None
    if any(named_season(os.path.splitext(v[0])[0]) not in (None, own) for v in direct):
        return None
    return own


def _folder_of(kind, source, season, video, parts, unread):
    """The folder, inside the title folder, that a unit's files go to."""
    if kind != "series":
        return parts[:-1]
    if season is not None:
        return (f"S{season:02d}", *parts[:-1])
    if len(parts) > 1:
        number = parse_season_folder(parts[0])
        if number is not None:
            return (f"S{number:02d}", *parts[1:-1])
        number = parse_episode(parts[0], [])[0]  # a folder for one episode
        if number is not None:
            return (f"S{number:02d}", *parts[:-1])
        if video in source.videos:
            unread.append("/".join(parts))
        return parts[:-1]
    stem, ext = os.path.splitext(parts[0])
    if video in source.videos or (video is None and ext.lower() in SUBTITLES):
        number = named_season(stem)
        if number is not None:
            return (f"S{number:02d}",)
        unread.append(parts[0])
    return ()


def layout(kind, sources, dest):
    """{(source index, parts): target parts}, names that changed, and files
    with no season. ``sources`` come in the order that keeps names; ``dest`` is
    the index of the folder that stays, or None for a new one."""
    spelled = {}  # casefolded folder -> how it is written
    if dest is not None:
        for parts in sorted(sources[dest].dirs, key=len):
            spelled[low(parts)] = parts
    files, folders = set(), set()
    targets, renamed, unread = {}, [], []

    def spell(prefix):
        for end in range(1, len(prefix) + 1):
            key = low(prefix[:end])
            if key not in spelled:
                spelled[key] = (*spelled.get(key[:-1], ()), prefix[end - 1])
        return spelled.get(low(prefix), ())

    for index, source in enumerate(sources):
        season = _one_season(source) if kind == "series" else None
        for video, unit in _units(source):
            lead = video or unit[0]
            prefix = spell(_folder_of(kind, source, season, video, lead, unread))
            if any(low(prefix[:end]) in files for end in range(1, len(prefix) + 1)):
                raise MergeError(f"{'/'.join(prefix)} is both a file and a folder.")
            stem = os.path.splitext(lead[-1])[0]
            # "-trailer" stays last, or the scan would take it for a new video.
            cut = len(stem) - 8 if stem.casefold().endswith("-trailer") else len(stem)
            number = 1
            while True:
                mark = "" if number == 1 else f" ({number})"
                names = [p[-1][:cut] + mark + p[-1][cut:] for p in unit]
                wanted = [(*prefix, name) for name in names]
                if not any(low(w) in files or low(w) in folders for w in wanted):
                    break
                number += 1
            for parts, target in zip(unit, wanted):
                targets[index, parts] = target
                files.add(low(target))
                if target[-1] != parts[-1]:
                    renamed.append(target[-1])
            folders.update(low(prefix[:end]) for end in range(1, len(prefix) + 1))
    return targets, renamed, unread


def steps(sources, dest, targets, top, new_name):
    """[(kind, source, target)] in the order they are done: new folders, file
    moves, emptied folders, and the folder's own new name last."""
    here = sources[dest].path if dest is not None else f"{top}/{new_name}"
    have = {low(d) for d in sources[dest].dirs} if dest is not None else set()
    occupied = {low(p) for p in sources[dest].files} if dest is not None else set()
    result = [] if dest is not None else [("mkdir", here, "")]

    needed = {}
    for target in targets.values():
        for end in range(1, len(target)):
            needed.setdefault(low(target[:end]), target[:end])
    for key, parts in sorted(needed.items(), key=lambda n: (len(n[0]), n[0])):
        if key in occupied:
            raise MergeError(f"{'/'.join(parts)} is both a file and a folder.")
        if key not in have:
            result.append(("mkdir", "/".join((here, *parts)), ""))

    pending = []
    for (index, parts), target in targets.items():
        if index == dest and low(parts) == low(target):
            continue
        pending.append((index, parts, target))
    while pending:
        blocked = []
        for index, parts, target in pending:
            if low(target) in occupied:
                blocked.append((index, parts, target))
                continue
            result.append(("move", sources[index].disk_path(parts),
                           "/".join((here, *target))))
            if index == dest:
                occupied.discard(low(parts))
            occupied.add(low(target))
        if len(blocked) == len(pending):
            raise MergeError("Some files would have to swap names; rename one by hand.")
        pending = blocked

    empty = []
    for index, source in enumerate(sources):
        if source.loose:
            continue
        if index != dest:
            empty += [(source.path, d) for d in source.dirs] + [(source.path, ())]
            continue
        # In the folder that stays: only folders the moves themselves empty.
        gone = set()
        for folder in sorted(source.dirs, key=len, reverse=True):
            depth, key = len(folder), low(folder)
            if (key not in needed
                    and any(low(f[:depth]) == key for f in source.files)
                    and all(low(d) in gone for d in source.dirs
                            if len(d) == depth + 1 and low(d[:depth]) == key)):
                gone.add(key)
                empty.append((source.path, folder))
    empty.sort(key=lambda e: (-len(e[1]), e[0].casefold(), low(e[1])))
    result += [("rmdir", "/".join((path, *parts)), "") for path, parts in empty]

    if dest is not None and sources[dest].name != new_name:
        result.append(("rename", here, f"{top}/{new_name}"))
    return result
