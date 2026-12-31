"""Scan a registered drive's "Movies" and "Series" folders.

``scan`` only reads the disk. In the database it creates nothing: it marks
tracked files that are gone (or back), follows a changed drive letter and
follows a file renamed inside its title folder.
A scan also finishes what the user planned and then did by hand: a file
marked "move" that turns up on its target drive takes its record along, and
the record of a file marked "to delete" goes once the file is gone.
``add`` creates the folder and file rows for the folders the user ticked.
``replace`` and ``forget`` act on what the user confirmed about missing files.

One title folder (or one video lying directly in Movies or Series) is one
``MediaFolder``. All stored paths are relative to the drive's library root,
with "/", and are compared ignoring case, as Windows does.
"""
import os
import re
import sys
from dataclasses import dataclass, field

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import drives, subtitles, volumes
from .episodes import covered_keys, link_series, prune
from .filename_parser import has_imdb_id, normalize_imdb_id, parse_filename
from .models import MediaFile, MediaFolder

VIDEO_EXTENSIONS = {".mkv", ".mp4", ".avi"}
# Reported as skipped, so a film in one of these is not silently lost.
OTHER_VIDEO = {".m4v", ".mov", ".wmv", ".ts", ".m2ts", ".mpg", ".mpeg", ".webm", ".flv"}
ARCHIVES = {".rar", ".zip", ".7z", ".iso", ".img"}
EXTRA_FOLDERS = {
    "sample", "samples", "extra", "extras", "featurettes", "behind the scenes",
    "deleted scenes", "trailer", "trailers", "interviews",
}
SAMPLE_LIMIT = 300 * 1024 ** 2  # a bigger file called "sample" is a real one
MAX_DEPTH = 6
KINDS = {"movies": "movie", "series": "series"}

_SAMPLE = re.compile(r"(^|[._ -])sample([._ -]|$)", re.IGNORECASE)
_SXXEYY = re.compile(
    r"(?<![a-z0-9])s(\d{1,2})[\s._-]{0,3}e(\d{1,3})"
    r"((?:[\s._-]?e\d{1,3}|-e?\d{2}(?![\dp]))*)", re.IGNORECASE)
_NXNN = re.compile(r"(?<![a-z0-9])(\d{1,2})x(\d{2,3})(?![a-z0-9])", re.IGNORECASE)
_EPISODE_ONLY = re.compile(
    r"(?<![a-z0-9])(?:episode|ep|e)[\s._-]*(\d{1,3})(?![a-z0-9])", re.IGNORECASE)
_LEADING_NUMBER = re.compile(r"^(\d{1,3})(?=$|[\s._-])")
_SEASON_FOLDER = re.compile(
    r"(?<![a-z0-9])(?:season[\s._-]*|s)(\d{1,2})(?![a-z0-9])", re.IGNORECASE)
_PAREN_YEARS = re.compile(r"\(\s*((?:19|20)\d\d)\s*(?:[-–]\s*(?:(?:19|20)\d\d)?\s*)?\)")
_TITLE_END = re.compile(
    r"(?<![a-z0-9])(?:s\d{1,2}(?:[\s._-]{0,3}e\d{1,3})*|season[\s._-]*\d{1,2}|\d{1,2}x\d\d"
    r"|480p|576p|720p|1080p|2160p|bluray|web-?dl|webrip|hdtv)(?![a-z0-9])", re.IGNORECASE)


# ---------------------------------------------------------------- names

def parse_name(name):
    """(title, year, imdb_id) from a folder name or a video file's stem."""
    imdb_id = normalize_imdb_id(name)
    text = re.sub(r"\[.*?\]", " ", name)
    text = re.sub(r"(?:\s-\s)?\btt\d{7,10}\b", " ", text, flags=re.IGNORECASE)
    if " " not in text.strip():
        text = re.sub(r"[._]+", " ", text)
    year = None
    paren = _PAREN_YEARS.search(text)
    if paren:
        year, text = int(paren.group(1)), text[:paren.start()]
    else:
        end = _TITLE_END.search(text)
        if end and end.start():
            text = text[:end.start()]
        # The last year that is not the first word: "2001 A Space Odyssey 1968".
        found = [m for m in re.finditer(r"(?<!\w)(?:19|20)\d\d(?!\w)", text) if m.start()]
        if found:
            year, text = int(found[-1].group()), text[:found[-1].start()]
    text = re.sub(r"\s*(?:--|：|꞉|∶)\s*", ": ", text)  # stand-ins for ":"
    text = re.sub(r"\s+", " ", text).strip(" -._(")
    return text, year, imdb_id


def parse_season_folder(name):
    if name.strip().casefold() == "specials":
        return 0
    match = _SEASON_FOLDER.search(name)
    return int(match.group(1)) if match else None


def parse_episode(stem, folders):
    """(season, episode, last_episode) of a series file.

    ``folders`` are the folder names above it, the nearest one last.
    """
    in_folder = next(
        (s for s in map(parse_season_folder, reversed(folders)) if s is not None), None)
    match = _SXXEYY.search(stem)
    if match:
        more = [int(n) for n in re.findall(r"\d+", match.group(3))]
        first = int(match.group(2))
        last = max(more) if more and max(more) > first else None
        return int(match.group(1)), first, last
    match = _NXNN.search(stem)
    if match:
        return int(match.group(1)), int(match.group(2)), None
    match = _EPISODE_ONLY.search(stem)
    if not match and in_folder is not None:
        match = _LEADING_NUMBER.search(stem)
    return in_folder, int(match.group(1)) if match else None, None


# ---------------------------------------------------------------- disk

@dataclass
class DiskFile:
    path: str  # from the library root
    name: str
    size: int
    season: int | None = None
    episode: int | None = None
    last_episode: int | None = None


@dataclass
class Group:
    path: str  # the title folder, or the file itself when loose
    name: str
    kind: str
    loose: bool = False
    files: list = field(default_factory=list)


@dataclass
class Disk:
    root: str
    groups: dict = field(default_factory=dict)  # casefolded path -> Group
    tops: set = field(default_factory=set)  # casefolded "movies"/"series" that were read
    unreadable: list = field(default_factory=list)  # casefolded paths
    skipped: list = field(default_factory=list)
    subtitles: list = field(default_factory=list)  # subtitle file paths
    previous_scan: object = None
    renamed: list = field(default_factory=list)
    moved: list = field(default_factory=list)
    deleted: list = field(default_factory=list)
    kept: list = field(default_factory=list)  # warnings about marked files

    def checked(self, path):
        """True when the scan really looked at ``path``."""
        low = path.casefold()
        return low.split("/")[0] in self.tops and not any(
            low == u or low.startswith(u + "/") for u in self.unreadable)


def _long(path):
    """Let Windows open paths longer than 260 characters."""
    if sys.platform != "win32" or path.startswith("\\\\"):
        return path
    return "\\\\?\\" + os.path.abspath(path)


def _entries(disk, full, rel):
    try:
        with os.scandir(_long(full)) as found:
            entries = [e for e in found if not e.name.startswith((".", "$"))]
    except OSError:
        disk.unreadable.append(rel.casefold())
        return []
    return sorted(entries, key=lambda e: e.name.casefold())


def _take(disk, group, entry, rel, folders, extras):
    """Add one directory entry that is a file to ``group``."""
    stem, ext = os.path.splitext(entry.name)
    ext = ext.lower()
    reason = None
    if ext in ARCHIVES:
        reason = "archive or disc image, not opened"
    elif ext in OTHER_VIDEO:
        reason = "video type not supported"
    elif ext not in VIDEO_EXTENSIONS:
        if ext in subtitles.EXTENSIONS and not extras:
            disk.subtitles.append(rel)
        return
    try:
        size = entry.stat().st_size
    except OSError:
        disk.unreadable.append(rel.casefold())
        return
    if reason is None:
        if extras:
            reason = "in an extras or sample folder"
        elif size < SAMPLE_LIMIT and _SAMPLE.search(stem):
            reason = "sample"
        elif stem.casefold().endswith("-trailer"):
            reason = "trailer"
    if reason:
        disk.skipped.append({"path": rel, "reason": reason})
        return
    found = DiskFile(rel, entry.name, size)
    if group.kind == "series":
        found.season, found.episode, found.last_episode = parse_episode(stem, folders)
    group.files.append(found)


def _walk(disk, group, full, rel, folders, extras=False):
    for entry in _entries(disk, full, rel):
        child = f"{rel}/{entry.name}"
        if entry.is_dir(follow_symlinks=False):
            if len(folders) < MAX_DEPTH:
                _walk(disk, group, os.path.join(full, entry.name), child,
                      [*folders, entry.name],
                      extras or entry.name.casefold() in EXTRA_FOLDERS)
        else:
            _take(disk, group, entry, child, folders, extras)


def read_disk(root):
    disk = Disk(root)
    for top in _entries(disk, root, ""):
        kind = KINDS.get(top.name.casefold())
        if not kind or not top.is_dir():
            continue
        top_full = os.path.join(root, top.name)
        entries = _entries(disk, top_full, top.name)
        if top.name.casefold() in disk.unreadable:
            continue
        disk.tops.add(top.name.casefold())
        for entry in entries:
            rel = f"{top.name}/{entry.name}"
            group = Group(rel, entry.name, kind)
            if entry.is_dir(follow_symlinks=False):
                _walk(disk, group, os.path.join(top_full, entry.name), rel, [entry.name])
            else:
                group.loose = True
                _take(disk, group, entry, rel, [], False)
                if not group.files:
                    continue
            disk.groups[rel.casefold()] = group
    return disk


def library_path(drive):
    """The drive's library folder as connected right now."""
    if not drive.volume_serial:
        raise drives.DriveError("Connect this drive to a folder first.")
    matches = [v for v in volumes.list_volumes() if v.serial == drive.volume_serial]
    for volume in matches:  # cloned disks share a serial
        full = drives.folder_on(volume, drive.library_root)
        if drives.library_folders(full):
            return full
    raise drives.DriveError(
        'Its "Movies" and "Series" folders were not found.' if matches
        else "That drive is not connected.")


# ---------------------------------------------------------------- database

def _absolute(disk, path):
    return os.path.join(disk.root, *path.split("/"))


def _sync_known(drive, disk):
    """Mark tracked files and folders as present or missing."""
    on_disk = {f.path.casefold(): f for g in disk.groups.values() for f in g.files}
    now = timezone.now()
    for record in MediaFile.objects.filter(hard_drive=drive).exclude(relative_path=""):
        found = on_disk.get(record.relative_path.casefold())
        if found:
            changes = {"missing_since": None, "file_path": _absolute(disk, found.path),
                       "file_size_bytes": found.size}
        elif disk.checked(record.relative_path):
            changes = {"missing_since": record.missing_since or now}
        else:
            continue
        if any(getattr(record, k) != v for k, v in changes.items()):
            for key, value in changes.items():
                setattr(record, key, value)
            record.save(update_fields=[*changes, "updated_at"])
    for folder in MediaFolder.objects.filter(drive=drive):
        low = folder.relative_path.casefold()
        present = low in disk.groups
        if (present or disk.checked(low)) and folder.present != present:
            folder.present = present
            folder.save(update_fields=["present", "updated_at"])


def _record_name(record):
    return (record.file_name or re.split(r"[\\/]", record.file_path)[-1]).casefold()


def _match_known(drive, disk):
    """{casefolded disk path: record} for files the database already has.

    These are records typed in or imported before drives were scanned, and
    records whose file was moved or renamed by hand (now missing elsewhere).
    Name and size must agree, and the pairing must be the only possible one.
    """
    tracked = {
        p.casefold() for p in MediaFile.objects.filter(hard_drive=drive)
        .exclude(relative_path="").values_list("relative_path", flat=True)}
    loose_records = {}
    for record in MediaFile.objects.filter(relative_path=""):
        if record.hard_drive_id in (drive.id, None):
            loose_records.setdefault(_record_name(record), []).append(record)
    for record in MediaFile.objects.filter(missing_since__isnull=False):
        loose_records.setdefault(_record_name(record), []).append(record)

    pairs = []
    for group in disk.groups.values():
        for found in group.files:
            if found.path.casefold() in tracked:
                continue
            for record in loose_records.get(found.name.casefold(), []):
                same_size = bool(found.size) and record.file_size_bytes == found.size
                # A moved file, or a record with no drive: the size has to prove
                # it. A record naming this drive may also have no size.
                unsized_here = not (record.relative_path or record.hard_drive_id is None
                                    or record.file_size_bytes)
                fits = same_size or unsized_here
                if fits:
                    pairs.append((found.path.casefold(), record))
    per_path, per_record = {}, {}
    for path, record in pairs:
        per_path[path] = per_path.get(path, 0) + 1
        per_record[record.id] = per_record.get(record.id, 0) + 1
    matched = {path: record for path, record in pairs
               if per_path[path] == 1 and per_record[record.id] == 1}
    # Moved and renamed together: on the same drive the exact size is enough.
    taken = {r.id for r in matched.values()}
    for record, found in _same_size(
            [r for r in _gone(drive) if r.id not in taken],
            [f for _, f in _untracked(drive, disk) if f.path.casefold() not in matched]):
        matched[found.path.casefold()] = record
    return matched


def _gone(drive):
    """Records of this drive whose file a scan did not find."""
    return list(MediaFile.objects.filter(hard_drive=drive, missing_since__isnull=False)
                .exclude(relative_path="")
                .select_related("folder", "media_item", "episode__season"))


def _untracked(drive, disk):
    """(group, file) of every video on the disk that has no record here."""
    tracked = {
        p.casefold() for p in MediaFile.objects.filter(hard_drive=drive)
        .exclude(relative_path="").values_list("relative_path", flat=True)}
    return [(group, found) for group in disk.groups.values() for found in group.files
            if found.path.casefold() not in tracked]


def _same_size(records, files):
    """[(record, file)] where a size in bytes points one way only."""
    old, new = {}, {}
    for record in records:
        old.setdefault(record.file_size_bytes, []).append(record)
    for found in files:
        new.setdefault(found.size, []).append(found)
    return [(old[size][0], new[size][0]) for size in old
            if size and len(old[size]) == 1 and len(new.get(size, [])) == 1]


def _in_folder(record, group):
    return bool(record.folder) and (
        record.folder.relative_path.casefold() == group.path.casefold())


def _move_record(disk, record, group, found, other_release=False):
    """Point a record whose file is gone at the file that took its place."""
    needed = covered_keys([record])
    if group.kind == "series" and found.episode is None:  # the name lost its number
        found.season, found.episode, found.last_episode = (
            record.season_number, record.episode_number, record.last_episode_number)
    if other_release:  # read these from the new name
        record.quality = record.source = record.codec = ""
    _fill(record, found, group)
    record.file_path = _absolute(disk, found.path)
    record.save()
    link_series(record.media_item)
    prune(record.media_item, needed)


def _follow_renames(drive, disk):
    """A file renamed inside its title folder keeps its record."""
    untracked = _untracked(drive, disk)
    groups = {found.path: group for group, found in untracked}
    renamed = []
    for record, found in _same_size(_gone(drive), [f for _, f in untracked]):
        group = groups[found.path]
        if _in_folder(record, group):
            renamed.append({"from": record.relative_path, "to": found.path})
            _move_record(disk, record, group, found)
    return renamed


def _arrived(record, drive):
    """What both kinds of planned move clear once the file is on ``drive``."""
    if record.move_to_id == drive.id:
        record.move_to = None


def _still_there(record):
    """True when the old drive is connected and the file is still on it."""
    if not (record.hard_drive and record.relative_path):
        return False
    try:
        root = library_path(record.hard_drive)
    except drives.DriveError:
        return False
    return os.path.exists(_long(_absolute(Disk(root), record.relative_path)))


def _confirm_moves(drive, disk):
    """Files marked to move here that are now on this drive.

    Name and size must agree (the name alone when no size was recorded), and
    the pairing must be the only possible one.
    """
    waiting = list(MediaFile.objects.filter(move_to=drive, to_delete=False)
                   .exclude(hard_drive=drive)
                   .select_related("folder", "hard_drive", "media_item", "episode__season"))
    if not waiting:
        return
    by_name = {}
    for group, found in _untracked(drive, disk):
        by_name.setdefault(found.name.casefold(), []).append((group, found))
    pairs = [(record, group, found) for record in waiting
             for group, found in by_name.get(_record_name(record), [])
             if not record.file_size_bytes or record.file_size_bytes == found.size]
    per_path, per_record = {}, {}
    for record, _, found in pairs:
        per_path[found.path] = per_path.get(found.path, 0) + 1
        per_record[record.id] = per_record.get(record.id, 0) + 1
    rows = {}
    for record, group, found in pairs:
        if per_path[found.path] != 1 or per_record[record.id] != 1:
            continue
        old_drive = record.hard_drive
        note = {"from": record.file_path, "from_drive": old_drive.label if old_drive else "",
                "to": found.path, "old_still_there": _still_there(record)}
        # A file moved without its season folder keeps what was known.
        if group.kind == "series":
            if found.episode is None:
                found.season, found.episode, found.last_episode = (
                    record.season_number, record.episode_number, record.last_episode_number)
            elif found.season is None and found.episode == record.episode_number:
                found.season = record.season_number
        row = _folder_row(drive, group, [record])
        _fill(record, found, group)
        record.hard_drive, record.folder, record.move_to = drive, row, None
        record.file_path = _absolute(disk, found.path)
        record.save()
        rows[row.id] = row
        disk.moved.append(note)
    for row in rows.values():
        _link(row)


def _delete_records(records):
    """Delete file records, and the placeholder episodes only they needed."""
    needed = {}
    for record in records:
        if record.media_item:
            needed.setdefault(record.media_item, set()).update(covered_keys([record]))
    MediaFile.objects.filter(pk__in=[r.id for r in records]).delete()
    for item, keys in needed.items():
        prune(item, keys)


def _confirm_deletions(drive, disk):
    """The user deleted a file marked "to delete": its record goes too.

    Not while the file may only have been renamed or put elsewhere: the record
    stays when a file of its name or size is here without a record of its own,
    or when part of the drive could not be read.
    """
    records = [r for r in _gone(drive) if r.to_delete]
    # Added by hand and never seen by a scan: gone if nothing here is it.
    records += MediaFile.objects.filter(
        hard_drive=drive, to_delete=True, relative_path="").select_related(
        "folder", "media_item", "episode__season")
    if not records or not disk.tops or disk.unreadable:
        return
    names, sizes = set(), set()
    for _, found in _untracked(drive, disk):
        names.add(found.name.casefold())
        sizes.add(found.size)
    for skipped in disk.skipped:
        names.add(skipped["path"].rsplit("/", 1)[-1].casefold())
        try:
            sizes.add(os.path.getsize(_long(_absolute(disk, skipped["path"]))))
        except OSError:
            pass
    gone = []
    for record in records:
        name = _record_name(record)
        if record.file_path and os.path.isabs(record.file_path) and os.path.exists(
                _long(record.file_path)):
            continue
        if name in names or record.file_size_bytes in sizes:
            disk.kept.append(
                f"{record.file_path or record.file_name} is marked to delete, but a file "
                "of the same name or size is still on this drive, so its record is kept.")
            continue
        if name:
            gone.append(record)
    if not gone:
        return
    disk.deleted = [{"path": r.relative_path or r.file_path or r.file_name} for r in gone]
    folders = {r.folder_id for r in gone if r.folder_id}
    _delete_records(gone)
    MediaFolder.objects.filter(pk__in=folders, present=False, files=None).delete()


def _replacements(drive, disk):
    """[(record, group, file)]: the same episode, in the same series folder,
    under another name and size. Only the user can say whether it is the same.
    """
    known = _match_known(drive, disk)
    gone = _gone(drive)
    untracked = [(g, f) for g, f in _untracked(drive, disk) if f.path.casefold() not in known]
    taken = {r.id for r in known.values()}
    pairs = []
    for group, found in untracked:
        if group.kind != "series" or found.episode is None:
            continue
        number = (found.season, found.episode, found.last_episode)
        old = [r for r in gone if _in_folder(r, group) and r.id not in taken
               and (r.season_number, r.episode_number, r.last_episode_number) == number]
        new = [f for g, f in untracked
               if g is group and (f.season, f.episode, f.last_episode) == number]
        if len(old) == 1 and len(new) == 1:
            pairs.append((old[0], group, found))
    return pairs


def _describe(group):
    """(title, year, imdb_id) of a folder or loose file."""
    stem = os.path.splitext(group.name)[0] if group.loose else group.name
    title, year, imdb_id = parse_name(stem)
    # "AGT": the file names know the full title.
    if (group.kind == "series" and not group.loose and group.files
            and len(title) <= 4 and title.isupper()):
        longer = parse_name(os.path.splitext(group.files[0].name)[0])[0]
        if " " in longer:
            title = longer
    return title or stem, year, imdb_id


def _notes(group):
    notes = []
    if group.loose:
        notes.append(f'Lies directly in "{group.path.split("/")[0]}", not in a folder.')
    if not group.files:
        notes.append("No video files.")
    elif group.kind == "series":
        unknown = sum(f.episode is None for f in group.files)
        if unknown:
            notes.append(f"{unknown} file(s) without an episode number.")
    elif len(group.files) > 1:
        notes.append(f"{len(group.files)} video files in one film folder.")
    return notes


def _report(drive, disk, since=None):
    """``since``: files that went missing before it are old news."""
    records = list(MediaFile.objects.filter(hard_drive=drive)
                   .exclude(relative_path="").select_related("folder", "move_to"))
    tracked = {r.relative_path.casefold() for r in records}
    known = _match_known(drive, disk)
    folders = {f.relative_path.casefold(): f
               for f in MediaFolder.objects.filter(drive=drive).select_related("media_item")}

    gone = {}  # group path (casefolded) -> records no longer on disk
    for record in records:
        if record.missing_since:
            key = record.folder.relative_path if record.folder else "/".join(
                record.relative_path.split("/")[:2])
            gone.setdefault(key.casefold(), []).append(record)

    items = []
    for key in sorted(set(disk.groups) | set(gone)):
        group = disk.groups.get(key)
        row = folders.get(key)
        missing = gone.get(key, [])
        if group is None:
            path = row.relative_path if row else "/".join(
                missing[0].relative_path.split("/")[:2])
            group = Group(path, path.split("/")[-1], KINDS.get(key.split("/")[0], "movie"))
            notes = []
        else:
            notes = _notes(group)
        files = []
        for found in group.files:
            low = found.path.casefold()
            status = "added" if low in tracked else "known" if low in known else "new"
            files.append({
                "path": found.path[len(group.path):].lstrip("/") or found.name,
                "size": found.size, "season": found.season, "episode": found.episode,
                "last_episode": found.last_episode, "status": status})
        files += [{
            "path": r.relative_path[len(group.path):].lstrip("/") or r.file_name,
            "size": r.file_size_bytes, "season": r.season_number,
            "episode": r.episode_number, "last_episode": r.last_episode_number,
            "status": "missing", "id": r.id,
            "new_loss": since is None or r.missing_since >= since,
            "moving_to": r.move_to.label if r.move_to else ""} for r in missing]
        waiting = sum(f["status"] in ("new", "known") for f in files)
        if waiting:
            status = "new" if waiting == len(files) else "partial"
        elif missing:
            status = "missing"
        else:
            status = "added" if files else "empty"
        title, year, imdb_id = _describe(group)
        item = row.media_item if row else None
        items.append({
            "path": group.path, "name": group.name, "kind": group.kind,
            "loose": group.loose, "title": title, "year": year, "imdb_id": imdb_id,
            "status": status, "files": files, "notes": notes,
            "linked_id": str(item.id) if item else "",
            "linked_title": item.title_en if item else "",
        })

    statuses = [f["status"] for item in items for f in item["files"]]
    warnings = [f'No "{name}" folder on this drive.'
                for name in drives.LIBRARY_FOLDERS
                if name.casefold() not in disk.tops and name.casefold() not in disk.unreadable]
    warnings += [f'Could not read "{p}"; nothing in it was marked missing.'
                 for p in disk.unreadable]
    return {
        "items": items,
        "skipped": disk.skipped,
        "warnings": warnings + disk.kept,
        "summary": {
            "folders": sum(1 for i in items if i["files"]),
            "files": sum(s != "missing" for s in statuses),
            "new": sum(s in ("new", "known") for s in statuses),
            "added": statuses.count("added"),
            "missing": statuses.count("missing"),
        },
        "newly_missing": sum(
            f.get("new_loss", False) for i in items for f in i["files"]),
        "since": since.isoformat() if since else None,
        "renamed": disk.renamed,
        "moved": disk.moved,
        "deleted": disk.deleted,
        "replacements": [{
            "id": record.id, "folder": group.name,
            "old": record.relative_path, "old_size": record.file_size_bytes,
            "new": found.path, "new_size": found.size,
            "season": found.season, "episode": found.episode,
            "last_episode": found.last_episode,
        } for record, group, found in _replacements(drive, disk)],
    }


def _start(drive):
    disk = read_disk(library_path(drive))
    disk.previous_scan = drive.last_scan_at
    _sync_known(drive, disk)
    _confirm_moves(drive, disk)
    disk.renamed = _follow_renames(drive, disk)
    _confirm_deletions(drive, disk)
    subtitles.update(drive, disk)
    drive.last_scan_at = timezone.now()
    drive.save(update_fields=["last_scan_at", "updated_at"])
    return disk


def _since(value, disk):
    """The client's ``since`` keeps what was news when the user pressed Scan."""
    try:
        return parse_datetime(value) if value else disk.previous_scan
    except (TypeError, ValueError):
        return disk.previous_scan


@transaction.atomic
def scan(drive):
    disk = _start(drive)
    return _report(drive, disk, disk.previous_scan)


@transaction.atomic
def replace(drive, record_id, path, since=None):
    """The user confirmed that this new file is the one that went missing."""
    disk = _start(drive)
    for record, group, found in _replacements(drive, disk):
        if record.id == record_id and found.path == path:
            disk.renamed.append({"from": record.relative_path, "to": found.path})
            _move_record(disk, record, group, found, other_release=True)
            subtitles.update(drive, disk)
            return _report(drive, disk, _since(since, disk))
    raise drives.DriveError("That pair no longer holds. Scan the drive again.")


@transaction.atomic
def forget(drive, ids=None):
    """Delete records of missing files (all of them without ``ids``).

    Only the database changes. A folder that is gone and has no file left goes
    too; titles stay. "All of them" leaves out files waiting to be found on
    the drive they are being moved to.
    """
    records = [r for r in _gone(drive)
               if (r.id in ids if ids is not None else not r.move_to_id)]
    folders = {r.folder_id for r in records if r.folder_id}
    _delete_records(records)
    empty = MediaFolder.objects.filter(drive=drive, present=False, files=None)
    if ids is not None:
        empty = empty.filter(pk__in=folders)
    empty.delete()
    return len(records)


def _folder_row(drive, group, adopted):
    """The folder's row: the existing one, a moved one, or a new one."""
    for row in MediaFolder.objects.filter(drive=drive):
        if row.relative_path.casefold() == group.path.casefold():
            return row
    title, year, imdb_id = _describe(group)
    values = {"relative_path": group.path, "kind": group.kind,
              "parsed_title": title[:300], "parsed_year": year, "present": True}
    old = {r.folder_id for r in adopted if r.folder_id}
    if len(old) == 1:  # the whole folder was renamed: keep its match and link
        row = MediaFolder.objects.get(pk=old.pop())
        moved_ids = [r.id for r in adopted]
        if (row.drive_id == drive.id and not row.present
                and not row.files.exclude(pk__in=moved_ids).exists()):
            for key, value in values.items():
                setattr(row, key, value)
            if imdb_id and not row.media_item_id and row.state != "ignored":
                # The new name carries an id: match it exactly again.
                row.imdb_id, row.state = imdb_id, "new"
            row.save()
            return row
    return MediaFolder.objects.create(drive=drive, imdb_id=imdb_id, **values)


def _fill(record, found, group):
    """What the disk and the file name say about a file."""
    record.file_name = found.name[:300]
    record.file_size_bytes = found.size
    record.relative_path = found.path
    record.missing_since = None
    if group.kind == "series" and not record.episode_by_hand:
        before = (record.season_number, record.episode_number)
        record.season_number = found.season
        record.episode_number = found.episode
        record.last_episode_number = found.last_episode
        # Renamed to another number: tie it again.
        if before[1] is not None and before != (found.season, found.episode):
            record.episode = None
    parsed = parse_filename(found.name)
    for name in ("quality", "source", "codec"):
        if not getattr(record, name):
            setattr(record, name, parsed[name])
    if parsed["is_multi_part"]:
        record.is_multi_part, record.part_number = True, parsed["part_number"]


def reread_numbers(record, kind):
    """Set the file's season and episode from its path again."""
    parts = (record.relative_path or "").split("/")
    season = episode = last = None
    if kind == "series" and len(parts) > 1:
        season, episode, last = parse_episode(os.path.splitext(parts[-1])[0], parts[1:-1])
    record.season_number = season
    record.episode_number = episode
    record.last_episode_number = last


def _link(row):
    """A folder whose files all belong to one title is linked to it."""
    if row.media_item_id:
        row.files.filter(media_item=None).update(media_item=row.media_item_id)
        link_series(row.media_item)
        return
    items = set(row.files.exclude(media_item=None).values_list("media_item", flat=True))
    if len(items) != 1:
        return
    row.media_item_id = items.pop()
    row.state = "linked"
    stored = row.media_item.imdb_id
    row.imdb_id = stored if has_imdb_id(stored) else ""
    row.save(update_fields=["media_item", "state", "imdb_id", "updated_at"])
    row.files.filter(media_item=None).update(media_item=row.media_item_id)
    link_series(row.media_item)


@transaction.atomic
def add(drive, paths, since=None):
    """Store the files of the ticked folders. Running it twice changes nothing."""
    disk = _start(drive)
    known = _match_known(drive, disk)
    tracked = {
        p.casefold() for p in MediaFile.objects.filter(hard_drive=drive)
        .exclude(relative_path="").values_list("relative_path", flat=True)}
    added = linked = 0
    not_found = []
    for path in dict.fromkeys(paths):
        group = disk.groups.get(str(path).casefold())
        if group is None:
            not_found.append(str(path))
            continue
        todo = [f for f in group.files if f.path.casefold() not in tracked]
        if not todo:
            continue
        adopted = [known[f.path.casefold()] for f in todo if f.path.casefold() in known]
        row = _folder_row(drive, group, adopted)
        for found in todo:
            record = known.get(found.path.casefold())
            if record:
                linked += 1
            else:
                record = MediaFile()
                added += 1
            _fill(record, found, group)
            record.hard_drive = drive
            _arrived(record, drive)
            record.folder = row
            record.file_path = _absolute(disk, found.path)
            record.save()
        _link(row)
    subtitles.update(drive, disk)  # for the files just added
    result = _report(drive, disk, _since(since, disk))
    result["done"] = {"added": added, "matched": linked, "not_found": not_found}
    return result
