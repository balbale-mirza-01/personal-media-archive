"""M8 and M9: give linked title folders their standard names and merge the
folders of one title, with undo.

Rules for touching the disk:

* folders are renamed, and files move into season folders or into the one
  folder of their title; no file is deleted or overwritten, a file whose name
  is taken gets " (2)", and only an empty folder is removed;
* only paths under a registered drive's "Movies" and "Series" folders;
* every change is journalled in ``FileOperation`` before it is made, so it can
  be undone, and an interrupted one is sorted out from what is on the disk;
* a failure reverts that title's own changes and the others carry on.

All stored paths are relative to the drive's library root, with "/".
"""
import hashlib
import json
import os
import re
import threading
import uuid

from django.db import transaction
from django.db.models import Q

from . import merge, naming
from .filename_parser import has_imdb_id
from .library_scan import (
    OTHER_VIDEO, VIDEO_EXTENSIONS, _long, library_path, parse_season_folder, read_disk)
from .models import FileOperation, MediaFile, MediaFolder

MAX_PATH = 259
MAX_NAME = 255
VIDEOS = VIDEO_EXTENSIONS | OTHER_VIDEO
_TAGS = re.compile(
    r"(?:[._ -](?:en|eng|english|fa|fas|per|persian|farsi|ar|ara|de|ger|fr|fre|es|spa"
    r"|it|ita|forced|sdh|cc))*")

_lock = threading.Lock()  # one batch or undo at a time


class RenameError(Exception):
    pass


# ---------------------------------------------------------------- disk

def _full(root, rel):
    return os.path.join(root, *rel.split("/"))


def _disk(root, rel):
    """``rel`` for a disk call. Only the root is normalised: normalising the
    whole path would drop trailing dots and spaces, naming another folder."""
    return os.path.join(_long(root), *rel.split("/")) if rel else _long(root)


def _listing(root, rel):
    """Names in a folder. Other errors than "not there" are not swallowed."""
    try:
        return os.listdir(_disk(root, rel))
    except (FileNotFoundError, NotADirectoryError):
        return []


def _there(root, rel):
    """True when ``rel`` exists with exactly this spelling."""
    parent, _, name = rel.rpartition("/")
    return name in _listing(root, parent)


def _taken(root, source, target):
    """True when something other than ``source`` already has ``target``'s name."""
    parent, _, name = target.rpartition("/")
    if source.casefold() == target.casefold():
        return False
    return name.casefold() in {n.casefold() for n in _listing(root, parent)}


def _move(root, source, target):
    if _taken(root, source, target):
        raise FileExistsError(f"{target} already exists.")
    os.rename(_disk(root, source), _disk(root, target))


def _longest_tail(root, rel, seasons, wrap, moves):
    """Length of the longest path below the folder, as it will be afterwards."""
    base = _disk(root, rel)
    longest = 0
    for current, dirs, files in os.walk(base):
        inside = os.path.relpath(current, base)
        parts = [] if inside == "." else inside.split(os.sep)
        for name in [*dirs, *files]:
            tail = [*parts, name]
            tail[0] = seasons.get(tail[0], tail[0])
            if len(tail) == 1 and name in moves:
                tail.insert(0, moves[name])
            if wrap:
                tail.insert(0, wrap)
            longest = max(longest, sum(len(p) + 1 for p in tail))
    return longest


# ---------------------------------------------------------------- records

def _record_paths(drive):
    return dict(MediaFile.objects.filter(hard_drive=drive)
                .exclude(relative_path="").values_list("pk", "relative_path"))


def _would_clash(paths, moves):
    """Would following these (source, target) moves give two records one path?

    Records of files that are missing count too: the path is unique per drive.
    ``paths`` {pk: path} is changed along the way.
    """
    for source, target in moves:
        low = source.casefold()
        moved = {pk: target + path[len(source):]
                 for pk, path in paths.items()
                 if path.casefold() == low or path.casefold().startswith(low + "/")}
        held = {path.casefold() for pk, path in paths.items() if pk not in moved}
        if any(path.casefold() in held for path in moved.values()):
            return True
        paths.update(moved)
    return False


# ---------------------------------------------------------------- preview

def _seasons(group):
    """What to do with a series folder's season folders.

    Returns (renames {old: new}, wrap, warnings). ``wrap`` is "S01" when the
    folder itself is one season and has to move into a title folder.
    """
    direct, subs = [], {}
    for file in group.files:
        parts = file.path.split("/")
        if len(parts) == 3:
            direct.append(file)
        else:
            subs.setdefault(parts[2], parse_season_folder(parts[2]))
    numbered = {name: n for name, n in subs.items() if n is not None}
    own = parse_season_folder(group.name)
    if own is not None and direct and not numbered:
        if all(f.season in (None, own) for f in direct):
            return {}, f"S{own:02d}", []
    existing = {p.split("/")[2].casefold() for p in (f.path for f in group.files)
                if p.count("/") > 2}
    renames, warnings = {}, []
    for name, number in sorted(numbered.items()):
        target = f"S{number:02d}"
        if name == target:
            continue
        twins = [n for n, other in numbered.items() if other == number]
        if len(twins) > 1 or (target.casefold() != name.casefold()
                              and target.casefold() in existing):
            warnings.append(f'"{name}" stays: season {number} has several folders.')
        else:
            renames[name] = target
    return renames, "", warnings


def _flat(root, group, renames):
    """Where the files lying directly in a series folder have to go.

    Returns ({file name: "S0n"}, names of the folders to create, warnings,
    True when a video or subtitle has to stay). The season comes from the
    file's own name; a file named after an episode's video goes with it.
    """
    files, folders = [], []
    for name in sorted(_listing(root, group.path), key=str.casefold):
        if name.startswith((".", "$")):
            continue
        full = _disk(root, f"{group.path}/{name}")
        if os.path.isdir(full):
            folders.append(name)
        elif os.path.isfile(full):
            files.append(name)
    videos = {f.path.split("/")[2] for f in group.files if f.path.count("/") == 2}
    moves, create, warnings, unread = {}, [], [], []
    existing = {renames.get(d, d).casefold(): (d, renames.get(d, d)) for d in folders}
    taken = {n.casefold() for n in files}

    def place(name, season):
        """Plan one move; False (with a warning) when it cannot be made."""
        target = f"S{season:02d}"
        if target.casefold() in existing:
            now, target = existing[target.casefold()]
            if name.casefold() in {
                    n.casefold() for n in _listing(root, f"{group.path}/{now}")}:
                warnings.append(f'"{name}" stays: {target} already has that name.')
                return False
        elif target.casefold() in taken:
            warnings.append(f'"{name}" stays: a file is called {target}.')
            return False
        else:
            other = [d for d in folders if parse_season_folder(d) == season]
            if other:
                warnings.append(
                    f'"{name}" stays: season {season} is in "{other[0]}".')
                return False
            if target not in create:
                create.append(target)
        moves[name] = target
        return True

    stuck = False
    stems = {}  # video stem (casefolded) -> season folder, or None if it stays
    for name in [n for n in files if n in videos]:
        stem = os.path.splitext(name)[0]
        season = merge.named_season(stem)
        if season is None:
            unread.append(name)
        elif not place(name, season):
            stuck = True
        stems[stem.casefold()] = moves.get(name)
    # Videos of a type the scan does not take stay, and so do their subtitles.
    for name in files:
        stem, ext = os.path.splitext(name)
        if name not in videos and ext.lower() in OTHER_VIDEO:
            stems.setdefault(stem.casefold(), None)

    for name in [n for n in files if n not in videos]:
        stem, ext = os.path.splitext(name)
        if ext.lower() in OTHER_VIDEO:
            continue
        low = stem.casefold()
        owners = [s for s in stems if low == s or (
            low.startswith(s) and low[len(s)] in "._- ")]
        subtitle = ext.lower() in merge.SUBTITLES
        if owners:
            target = stems[max(owners, key=len)]
            if target and not place(name, int(target[1:])):
                stuck = True
        elif subtitle:
            season = merge.named_season(stem)
            if season is None:
                unread.append(name)
            elif not place(name, season):
                stuck = True

    if unread:
        shown = ", ".join(unread[:5]) + (
            f" and {len(unread) - 5} more" if len(unread) > 5 else "")
        warnings.append(f"Stays, no season in the name: {shown}")
    create = sorted(set(create) & set(moves.values()))
    return moves, create, warnings, bool(stuck or unread)


def _token(row):
    """What the preview showed; apply does nothing that differs from it."""
    seasons = ",".join(f"{s['from']}>{s['to']}" for s in row["seasons"])
    moves = ",".join(f"{m['file']}>{m['to']}" for m in row["moves"])
    return f"{row['new_name']}|{row['wrap']}|{seasons}|{moves}"


def _row(drive, root, folder, group, update):
    """The preview row of one folder, or None when nothing has to change."""
    item = folder.media_item
    path = group.path if group else folder.relative_path  # the spelling on disk
    top, name = path.split("/")[:2]
    row = {
        "folder": folder.pk, "kind": folder.kind, "path": path,
        "old_name": name, "new_name": "", "title": item.title_en,
        "title_id": str(item.pk), "status": "blocked", "reason": "",
        "warnings": [], "seasons": [], "wrap": "", "moves": [], "create": [],
        "dropped": [], "token": "", "merge": False,
    }

    def blocked(reason):
        row["reason"] = reason
        return row

    if group is None:
        return blocked("Not found on the drive. Scan it again.")
    standard = naming.is_standard(name, folder.kind, item.imdb_id)
    renames, wrap, row["warnings"] = (
        _seasons(group) if folder.kind == "series" else ({}, "", []))
    for old, new in list(renames.items()):  # e.g. an "S01" holding only subtitles
        if _taken(root, f"{path}/{old}", f"{path}/{new}"):
            del renames[old]
            row["warnings"].append(f'"{old}" stays: "{new}" already exists.')
    moves, create, stays = {}, [], False
    if folder.kind == "series" and not wrap:
        moves, create, notes, stays = _flat(root, group, renames)
        row["warnings"] += notes
    keep = standard and not update and not wrap
    if keep and not renames and not moves:
        return blocked("Move these files by hand.") if stays else None
    if not has_imdb_id(item.imdb_id):
        return blocked("The title has no IMDb id.")
    if not keep:
        if not item.year:
            return blocked("The title has no year.")
        if not any((item.imdb_genres or {}).values()):
            return blocked("Refresh this title first (Library > Queue, Refresh).")

    if _changed(drive, folder, group):
        return blocked("Changed since the last scan. Scan and add it again.")

    tail = _longest_tail(root, path, renames, wrap, moves)
    base = len(os.path.join(root, top)) + 1

    def fits(candidate):
        return len(candidate) <= MAX_NAME and base + len(candidate) + tail <= MAX_PATH

    if keep:
        new_name = name if fits(name) else None
    else:
        new_name, row["dropped"] = naming.fitting(item, fits)
    if new_name is None:
        return blocked("The path would be too long, even without interests.")
    if not keep and not naming.has_title(item):
        return blocked("The title cannot be used as a folder name.")
    row["new_name"] = new_name
    row["seasons"] = [{"from": a, "to": b} for a, b in renames.items()]
    row["wrap"] = wrap
    row["moves"] = [{"file": n, "to": to} for n, to in moves.items()]
    row["create"] = create
    if new_name == name and not renames and not wrap and not moves:
        return blocked("Move these files by hand.") if stays else None

    target = f"{top}/{new_name}"
    if _taken(root, path, target) or (wrap and target.casefold() == path.casefold()):
        return blocked("A folder or file with the new name already exists.")
    changes = [(source, to) for kind, source, to in _steps(row) if kind != "mkdir"]
    if _would_clash(_record_paths(drive), changes):
        return blocked("Records of other or missing files already use a new path.")
    if target.casefold() != path.casefold():
        clash = MediaFolder.objects.filter(
            drive=drive, relative_path__iexact=target).exclude(pk=folder.pk)
        files = MediaFile.objects.filter(
            hard_drive=drive, relative_path__istartswith=target + "/"
        ).exclude(folder=folder)
        if files.exists() or clash.exclude(present=False).exists() or (
                clash.filter(files__isnull=False).exists()):
            return blocked("Old records already use the new name.")
    row["status"], row["token"] = "ready", _token(row)
    return row


def _changed(drive, folder, group):
    """True when the disk and the records of one folder or loose file differ."""
    on_disk = {f.path.casefold() for f in group.files}
    records = MediaFile.objects.filter(
        Q(relative_path__iexact=folder.relative_path)
        | Q(relative_path__istartswith=folder.relative_path + "/"), hard_drive=drive)
    known = {r.relative_path.casefold() for r in records}
    expected = {r.relative_path.casefold() for r in records if r.missing_since is None}
    return bool(on_disk - known or expected - on_disk)


# ---------------------------------------------------------------- merge

def _is_link(path):
    """A symbolic link or a Windows junction."""
    return os.path.islink(path) or (
        hasattr(os.path, "isjunction") and os.path.isjunction(path))


def _source(root, group):
    """Everything in one title folder (or a loose file with its companions)."""
    path = group.path
    videos = [f.path for f in group.files]
    if group.loose:
        name = path.partition("/")[2]
        return merge.Source(path, True, [(name,)], [], {(name,)} if videos else set())
    base = _disk(root, path)
    if _is_link(base):
        raise merge.MergeError(f"{path} is a link to another place.")

    def fail(error):
        raise error

    files, dirs = [], []
    for current, folders, names in os.walk(base, onerror=fail):
        inside = os.path.relpath(current, base)
        parts = () if inside == "." else tuple(inside.split(os.sep))
        for name in [*folders, *names]:
            full = os.path.join(current, name)
            if _is_link(full):
                raise merge.MergeError(f"{path} holds a link to another place.")
        dirs += [(*parts, name) for name in folders]
        files += [(*parts, name) for name in names]
    scanned = {tuple(v.split("/")[2:]) for v in videos}
    return merge.Source(path, False, files, dirs, scanned)


def _belongs(stem, video_stem):
    """Beside loose videos of any title, only the video's own name, at most with
    language tags: "Up in the Air" does not belong to "Up"."""
    stem, video_stem = stem.casefold(), video_stem.casefold()
    return stem.startswith(video_stem) and bool(
        _TAGS.fullmatch(stem[len(video_stem):]))


def _loose_companions(root, sources, top):
    """Adds the subtitles and the like beside loose videos to their source."""
    names = [n for n in _listing(root, top) if not n.startswith((".", "$"))
             and os.path.isfile(_disk(root, f"{top}/{n}"))]
    stems = {os.path.splitext(n)[0] for n in names
             if os.path.splitext(n)[1].lower() in VIDEOS}
    taken = {s.name.casefold() for s in sources if s.loose}
    for source in [s for s in sources if s.loose and s.path.split("/")[0] == top]:
        mine = os.path.splitext(source.name)[0]
        for name in names:
            stem, ext = os.path.splitext(name)
            if name.casefold() in taken or ext.lower() in VIDEOS:
                continue
            owners = [s for s in stems if _belongs(stem, s)]
            if owners and max(owners, key=len).casefold() == mine.casefold() and (
                    ext.lower() in merge.SUBTITLES or stem.casefold() == mine.casefold()):
                taken.add(name.casefold())
                source.files.append((name,))


def _main_first(member):
    folder, group = member
    name = group.name if group else folder.relative_path
    return (bool(group and group.loose), -len(group.files) if group else 0,
            not naming.is_standard(name, folder.kind, folder.media_item.imdb_id),
            folder.relative_path.casefold())


def _copies(kind, group_list):
    """A warning when a film or an episode is there more than once."""
    files = [f for group in group_list for f in group.files]
    if kind == "movie":
        return [f"{len(files)} video files for this film; all are kept."] \
            if len(files) > 1 else []
    seen = {}
    for file in files:
        if file.season is not None and file.episode is not None:
            key = f"S{file.season:02d}E{file.episode:02d}"
            seen[key] = seen.get(key, 0) + 1
    twice = sorted(k for k, n in seen.items() if n > 1)
    return [f"More than one copy of {', '.join(twice)}; all are kept."] if twice else []


def _merge_row(drive, root, members, update):
    """The preview row of a title with several folders, or a loose video."""
    folder, group = members[0]
    item, kind = folder.media_item, folder.kind
    path = group.path if group else folder.relative_path
    top, name = path.split("/")[0], path.split("/")[1]
    loose_only = all(g and g.loose for _, g in members)
    row = {
        "folder": folder.pk, "kind": kind, "path": path, "old_name": name,
        "new_name": "", "title": item.title_en, "title_id": str(item.pk),
        "status": "blocked", "reason": "", "warnings": [], "seasons": [], "wrap": "",
        "moves": [], "create": [], "dropped": [], "token": "", "merge": True,
        "sources": [g.path if g else f.relative_path for f, g in members],
        "files": [], "removed": [],
    }

    def blocked(reason):
        row["reason"] = reason
        return row

    if any(g is None for _, g in members):
        return blocked("A folder of this title could not be read. Scan the drive again.")
    if len({p.split("/")[0].casefold() for p in row["sources"]}) > 1 or len(
            {f.kind for f, _ in members}) > 1:
        return blocked("This title is in both Movies and Series; move one by hand.")
    if not has_imdb_id(item.imdb_id):
        return blocked("The title has no IMDb id.")
    for member, its in members:
        if _changed(drive, member, its):
            return blocked(f"{its.path} changed since the last scan. Scan and add it again.")

    try:
        sources = [_source(root, g) for _, g in members]
        _loose_companions(root, sources, top)
        dest = next((i for i, s in enumerate(sources) if not s.loose and naming.is_standard(
            s.name, kind, item.imdb_id)), None)
        if dest is None and not loose_only:
            dest = 0
        keep = dest is not None and not update and naming.is_standard(
            sources[dest].name, kind, item.imdb_id)
        if not keep:
            if not item.year:
                return blocked("The title has no year.")
            if not any((item.imdb_genres or {}).values()):
                return blocked("Refresh this title first (Library > Queue, Refresh).")
        targets, renamed, unread = merge.layout(kind, sources, dest)

        # Longest path below the title folder, counting folders already there.
        tails = [len("/".join(t)) + 1 for t in targets.values()]
        if dest is not None:
            tails += [len("/".join(d)) + 1 for d in sources[dest].dirs]
        longest = max(tails, default=0)
        base = len(os.path.join(root, top)) + 1
        if any(len(part) > MAX_NAME for t in targets.values() for part in t):
            return blocked("A file name would be too long.")

        def fits(candidate):
            return len(candidate) <= MAX_NAME and base + len(candidate) + longest <= MAX_PATH

        if keep:
            new_name = sources[dest].name if fits(sources[dest].name) else None
        else:
            new_name, row["dropped"] = naming.fitting(item, fits)
        if new_name is None:
            return blocked("The path would be too long, even without interests.")
        if not keep and not naming.has_title(item):
            return blocked("The title cannot be used as a folder name.")
        steps = merge.steps(sources, dest, targets, top, new_name)
    except merge.MergeError as exc:
        return blocked(str(exc))
    except OSError as exc:
        return blocked(f"A folder could not be read: {_why(exc)}")

    target = f"{top}/{new_name}"
    here = sources[dest].path if dest is not None else None
    if (here is None or here.casefold() != target.casefold()):
        if _taken(root, here or f"{top}/", target):
            return blocked("A folder or file with the new name already exists.")
        own = [f.pk for f, _ in members]
        clash = MediaFolder.objects.filter(
            drive=drive, relative_path__iexact=target).exclude(pk__in=own)
        if clash.filter(present=True).exists() or clash.filter(files__isnull=False).exists() \
                or MediaFile.objects.filter(
                    hard_drive=drive, relative_path__istartswith=target + "/"
                ).exclude(folder_id__in=own).exists():
            return blocked("Old records already use the new name.")
    changes = [(source, to) for op, source, to in steps if op in ("move", "rename")]
    if _would_clash(_record_paths(drive), changes):
        return blocked("Records of other or missing files already use a new path.")

    for (index, parts), to in targets.items():
        before = sources[index].disk_path(parts)
        if index != dest or "/".join(parts).casefold() != "/".join(to).casefold():
            row["files"].append({"from": before, "to": "/".join(to)})
    row["files"].sort(key=lambda f: f["to"].casefold())
    row["removed"] = [source for op, source, _ in steps if op == "rmdir"]
    row["warnings"] = _copies(kind, [g for _, g in members])
    if renamed:
        row["warnings"].append(
            f"Name already taken, so renamed: {', '.join(sorted(renamed)[:5])}"
            + (f" and {len(renamed) - 5} more" if len(renamed) > 5 else ""))
    if unread:
        row["warnings"].append(
            f"No season in the name, so left outside the season folders: "
            f"{', '.join(unread[:5])}")
    row["new_name"], row["status"] = new_name, "ready"
    row["steps"] = steps
    row["dest"] = here
    row["token"] = hashlib.sha256(
        json.dumps([new_name, steps]).encode("utf-8", "surrogatepass")).hexdigest()
    return row


def _plan(drive, root, update, only=None):
    disk = read_disk(root)
    rows, standard = [], 0
    titles = {}
    for folder in MediaFolder.objects.filter(
        drive=drive, state="linked", present=True, media_item__isnull=False,
    ).select_related("media_item").order_by("relative_path"):
        if folder.relative_path.count("/") != 1:
            continue
        group = disk.groups.get(folder.relative_path.casefold())
        if not disk.checked(folder.relative_path):
            group = None
        titles.setdefault(folder.media_item_id, []).append((folder, group))
    for members in titles.values():
        # A folder that is simply not there any more does not count.
        there = [m for m in members if m[1] is not None]
        members = sorted(there or members, key=_main_first)
        folder, group = members[0]
        if only is not None and folder.pk not in only:
            continue
        if len(members) > 1 or (group and group.loose):
            rows.append(_merge_row(drive, root, members, update))
            continue
        row = _row(drive, root, folder, group, update)
        if row is None:
            standard += 1
        else:
            rows.append(row)
    rows.sort(key=lambda r: r["path"].casefold())
    return {"rows": rows, "standard": standard}


def preview(drive, update=False):
    """What would be renamed. Changes nothing on the disk."""
    root = library_path(drive)
    if _lock.acquire(blocking=False):
        try:
            recover(drive, root)
        finally:
            _lock.release()
    plan = _plan(drive, root, update)
    for row in plan["rows"]:
        row.pop("steps", None)
    return plan


# ---------------------------------------------------------------- database

def _is_wrap(op):
    """A "move" of a whole title folder into "S0n", not of one file."""
    return op.kind == "move" and op.source.count("/") == 1 and bool(
        re.fullmatch(r"S\d{2,}", op.target.rpartition("/")[2]))


def _owner(drive, path):
    """The folder record a file at ``path`` belongs to (itself when loose)."""
    for candidate in (path, "/".join(path.split("/")[:2])):
        found = MediaFolder.objects.filter(
            drive=drive, relative_path__iexact=candidate).first()
        if found:
            return found
    return None


def _presence(op, path, present):
    MediaFolder.objects.filter(
        drive=op.drive, relative_path__iexact=path).update(present=present)


@transaction.atomic
def _follow(op, root, undo=False):
    """Point the records at where the folder is now, and set the status."""
    if op.kind in ("mkdir", "rmdir"):
        _presence(op, op.source, (op.kind == "mkdir") != undo)
    else:
        source, target = (op.target, op.source) if undo else (op.source, op.target)
        for record in MediaFile.objects.filter(
                Q(relative_path__iexact=source)
                | Q(relative_path__istartswith=source + "/"), hard_drive=op.drive):
            record.relative_path = target + record.relative_path[len(source):]
            record.file_path = _full(root, record.relative_path)
            fields = ["relative_path", "file_path", "updated_at"]
            if op.kind == "move" and not _is_wrap(op):
                owner = _owner(op.drive, record.relative_path)
                if owner and owner.pk != record.folder_id:
                    record.folder = owner
                    fields.append("folder")
            record.save(update_fields=fields)
        if op.kind == "move" and not _is_wrap(op):
            _presence(op, source, False)  # a loose file that left
            _presence(op, target, True)  # or came back
        folder = op.folder
        if folder is not None:
            folder.refresh_from_db()
            new = None
            if _is_wrap(op):  # a season moved into its title folder
                new = op.source if undo else op.target.rpartition("/")[0]
            elif op.kind == "rename" and (
                    folder.relative_path.casefold() == source.casefold()):
                new = target
            if new and new != folder.relative_path:
                # A forgotten record of a folder that is gone may hold the name.
                MediaFolder.objects.filter(
                    drive=op.drive, relative_path__iexact=new, present=False,
                    files__isnull=True).exclude(pk=folder.pk).delete()
                folder.relative_path = new
                folder.save(update_fields=["relative_path", "updated_at"])
    op.status = "undone" if undo else "done"
    op.error = ""
    op.save(update_fields=["status", "error", "updated_at"])


def _fail(op, message):
    op.status, op.error = "failed", message
    op.save(update_fields=["status", "error", "updated_at"])


def _record(op, root, put_back, undo=False):
    """Follow a disk change in the records, or take the disk change back."""
    try:
        _follow(op, root, undo=undo)
    except Exception as exc:  # whatever it was, disk and records must agree
        put_back()
        raise OSError(f"The database could not be updated: {exc}") from exc


def _revert(op, root):
    """Undo one finished operation on the disk and in the records."""
    if op.kind == "rmdir":
        path = _disk(root, op.source)
        made = not os.path.isdir(path)
        if made:
            os.mkdir(path)
        _record(op, root, lambda: made and os.rmdir(path), undo=True)
        return
    if op.kind == "mkdir":
        path = _disk(root, op.source)
        made = os.path.lexists(path)
        if made:
            os.rmdir(path)  # only ever an empty folder
        _record(op, root, lambda: made and os.mkdir(path), undo=True)
        return
    if not _there(root, op.target):
        # Already back (an undo cut short, or by hand): only the records are left.
        if _there(root, op.source):
            _follow(op, root, undo=True)
            return
        raise FileNotFoundError(f"{op.target} is no longer there.")
    if _is_wrap(op):
        parent, _, name = op.target.rpartition("/")
        if _listing(root, parent) != [name]:
            raise OSError(f"{parent} now holds other things too; move them out first.")
    if _would_clash(_record_paths(op.drive), [(op.target, op.source)]):
        raise OSError("Records of other or missing files already use the old path.")
    _move(root, op.target, op.source)
    _record(op, root, lambda: _move(root, op.source, op.target), undo=True)


def _why(exc):
    if isinstance(exc, PermissionError):
        return "Windows refused it. Is a file in this folder open (player, torrent)?"
    return getattr(exc, "strerror", None) or str(exc)


def recover(drive, root):
    """Sort out operations that were journalled but never marked finished."""
    for op in FileOperation.objects.filter(drive=drive, status="planned"):
        # One that cannot be checked now stays "planned" and is tried again.
        try:
            if not os.path.isdir(_disk(root, op.source.split("/")[0])):
                continue
            source = _there(root, op.source)
            if op.kind == "mkdir":
                done, not_done = source, not source
            elif op.kind == "rmdir":
                done, not_done = not source, source
            else:
                target = _there(root, op.target)
                done, not_done = target and not source, source and not target
            if done:
                _follow(op, root)
            else:
                _fail(op, "Interrupted before it was done." if not_done
                      else "Interrupted. Check this folder by hand.")
        except Exception as exc:
            op.error = str(exc)
            op.save(update_fields=["error", "updated_at"])
    # A folder made for files that never moved in is removed again.
    for made in FileOperation.objects.filter(
            drive=drive, kind="mkdir", status="done").order_by("-id"):
        moves = FileOperation.objects.filter(
            batch_id=made.batch_id, folder_id=made.folder_id, kind="move",
            target__istartswith=made.source + "/")
        if not moves.filter(status__in=["done", "planned"]).exists():
            try:
                _revert(made, root)
            except OSError:
                pass  # in use, or no longer empty: left for the user


# ---------------------------------------------------------------- apply, undo

def _steps(row):
    """(kind, source, target) in the order they are done."""
    if row["merge"]:
        return row["steps"]
    old = row["path"]
    top = old.split("/")[0]
    new = f"{top}/{row['new_name']}"
    steps = [("rename", f"{old}/{s['from']}", f"{old}/{s['to']}")
             for s in row["seasons"]]
    steps += [("mkdir", f"{old}/{name}", "") for name in row["create"]]
    steps += [("move", f"{old}/{m['file']}", f"{old}/{m['to']}/{m['file']}")
              for m in row["moves"]]
    if row["wrap"]:
        steps += [("mkdir", new, ""), ("move", old, f"{new}/{row['wrap']}")]
    elif new != old:
        steps.append(("rename", old, new))
    return steps


def _destination(drive, row):
    """The record of the folder a merge ends up in, made before the merge."""
    if row["dest"] is not None:
        return MediaFolder.objects.get(drive=drive, relative_path__iexact=row["dest"])
    lead = MediaFolder.objects.get(pk=row["folder"])
    path = row["steps"][0][1]  # the new folder
    values = {"kind": lead.kind, "media_item": lead.media_item, "state": "linked",
              "imdb_id": lead.imdb_id, "present": False}
    folder = MediaFolder.objects.filter(drive=drive, relative_path__iexact=path).first()
    if folder is None:
        return MediaFolder.objects.create(drive=drive, relative_path=path, **values)
    for key, value in {**values, "relative_path": path}.items():
        setattr(folder, key, value)
    folder.save()
    return folder


def _run(drive, root, batch, row):
    folder = (_destination(drive, row) if row["merge"]
              else MediaFolder.objects.get(pk=row["folder"]))
    with transaction.atomic():
        ops = [FileOperation.objects.create(
            batch_id=batch, kind=kind, drive=drive, drive_label=drive.label,
            folder=folder, source=source, target=target,
        ) for kind, source, target in _steps(row)]
    done = []
    for index, op in enumerate(ops):
        try:
            if op.kind == "mkdir":
                path = _disk(root, op.source)
                os.mkdir(path)
                _record(op, root, lambda: os.rmdir(path))
            elif op.kind == "rmdir":
                path = _disk(root, op.source)
                os.rmdir(path)  # fails, and undoes the rest, if not empty
                _record(op, root, lambda: os.mkdir(path))
            else:
                _move(root, op.source, op.target)
                _record(op, root, lambda: _move(root, op.target, op.source))
        except OSError as exc:
            message = _why(exc)
            _fail(op, message)
            for later in ops[index + 1:]:
                _fail(later, "Not run.")
            for earlier in reversed(done):
                try:
                    _revert(earlier, root)
                except OSError as again:
                    message += f" Putting {earlier.target} back failed: {_why(again)}"
            return message
        done.append(op)
    return ""


def apply(drive, wanted, update=False):
    """Rename the ticked folders. ``wanted`` is [(folder id, previewed token)].

    A folder is only touched when what would happen now is what was shown.
    """
    if not _lock.acquire(blocking=False):
        raise RenameError("Another rename is still running.")
    try:
        root = library_path(drive)
        recover(drive, root)
        rows = {r["folder"]: r for r in _plan(
            drive, root, update, only=[pk for pk, _ in wanted])["rows"]}
        batch = uuid.uuid4()
        results = []
        for pk, token in dict(wanted).items():
            row = rows.get(pk)
            if row is None or row["status"] != "ready" or row["token"] != token:
                error = (row or {}).get("reason") or "Changed since the preview."
            else:
                error = _run(drive, root, batch, row)
            results.append({"folder": pk, "ok": not error, "error": error})
        return {"batch": str(batch), "results": results}
    finally:
        _lock.release()


def _tops(op):
    """The title folders (or loose files) an operation touches."""
    return {"/".join(path.split("/")[:2]).casefold()
            for path in (op.source, op.target) if path}


def undo(batch):
    """Put back everything a batch changed, newest first."""
    if not _lock.acquire(blocking=False):
        raise RenameError("Another rename is still running.")
    try:
        ops = FileOperation.objects.filter(batch_id=batch).select_related("drive", "folder")
        first = ops.first()
        if first is None:
            raise RenameError("No such batch.")
        if first.drive is None:
            raise RenameError("That drive was removed from the app.")
        root = library_path(first.drive)
        recover(first.drive, root)
        stuck, errors, undone = set(), [], 0
        # A newer batch that changed the same folders has to be undone first.
        newest = max(o.pk for o in ops)
        later = set()
        for op in FileOperation.objects.filter(
                drive=first.drive, status="done", pk__gt=newest).exclude(kind="mkdir"):
            later |= _tops(op)
        for op in ops.filter(status="done"):
            if op.folder_id not in stuck and _tops(op) & later:
                stuck.add(op.folder_id)
                errors.append(f"{op.target or op.source}: undo the newer batch first.")
        for op in ops.filter(status="done").order_by("-id"):
            if op.folder_id in stuck:
                continue
            try:
                _revert(op, root)
                undone += 1
            except OSError as exc:
                op.error = _why(exc)
                op.save(update_fields=["error", "updated_at"])
                # A season folder that got new files is left, and a file that
                # is gone cannot come back: the rest is still undone.
                gone = (op.kind == "move" and not _is_wrap(op)
                        and isinstance(exc, FileNotFoundError))
                if not (op.kind == "mkdir" or gone):
                    stuck.add(op.folder_id)
                errors.append(f"{op.target or op.source}: {op.error}")
        return {"undone": undone, "errors": errors}
    finally:
        _lock.release()


def history(limit=20):
    """The latest batches, newest first."""
    batches = {}
    for op in FileOperation.objects.order_by("-id").iterator():
        batch = batches.get(op.batch_id)
        if batch is None:
            if len(batches) == limit:
                break
            batch = batches[op.batch_id] = {
                "batch": str(op.batch_id), "drive": op.drive_id,
                "drive_label": op.drive_label, "created": op.created_at, "operations": []}
        batch["operations"].insert(0, {
            "kind": op.kind, "source": op.source, "target": op.target,
            "status": op.status, "error": op.error})
    return list(batches.values())
