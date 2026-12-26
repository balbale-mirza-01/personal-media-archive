"""M8: give linked title folders their standard names, with undo.

Rules for touching the disk:

* folders are renamed; episode files lying directly in a series folder (and
  their subtitles) are moved into season folders; no file is renamed, deleted
  or overwritten;
* only paths under a registered drive's "Movies" and "Series" folders;
* every change is journalled in ``FileOperation`` before it is made, so it can
  be undone, and an interrupted one is sorted out from what is on the disk;
* a failure reverts that title's own changes and the others carry on.

All stored paths are relative to the drive's library root, with "/".
"""
import os
import threading
import uuid

from django.db import transaction
from django.db.models import Q

from . import naming
from .library_scan import (
    OTHER_VIDEO, _long, library_path, parse_episode, parse_season_folder, read_disk)
from .models import FileOperation, MediaFile, MediaFolder

MAX_PATH = 259
MAX_NAME = 255
SUBTITLES = {".srt", ".ass", ".ssa", ".sub", ".idx", ".vtt", ".sup", ".smi"}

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


def _named_season(stem):
    """The season a file's own name gives, never one taken from its folder."""
    season = parse_episode(stem, [])[0]
    return parse_season_folder(stem) if season is None else season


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
        season = _named_season(stem)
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
        subtitle = ext.lower() in SUBTITLES
        if owners:
            target = stems[max(owners, key=len)]
            if target and not place(name, int(target[1:])):
                stuck = True
        elif subtitle:
            season = _named_season(stem)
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
        "dropped": [], "token": "",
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
    if not item.imdb_id:
        return blocked("The title has no IMDb id.")
    if not keep:
        if not item.year:
            return blocked("The title has no year.")
        if not any((item.imdb_genres or {}).values()):
            return blocked("Refresh this title first (Library > Queue, Refresh).")

    others = [p for p in MediaFolder.objects.filter(
        drive=drive, media_item=item, present=True).exclude(pk=folder.pk)
        .values_list("relative_path", flat=True)
        if os.path.isdir(_disk(root, p))]
    if others:
        return blocked(f"Needs merge (M9): this title also has {others[0]}.")

    on_disk = {f.path.casefold() for f in group.files}
    records = MediaFile.objects.filter(
        hard_drive=drive, relative_path__istartswith=folder.relative_path + "/")
    known = {r.relative_path.casefold() for r in records}
    expected = {r.relative_path.casefold() for r in records if r.missing_since is None}
    if on_disk - known or expected - on_disk:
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


def _plan(drive, root, update, only=None):
    disk = read_disk(root)
    rows, standard, loose = [], 0, 0
    folders = MediaFolder.objects.filter(
        drive=drive, state="linked", present=True, media_item__isnull=False,
    ).select_related("media_item").order_by("relative_path")
    if only is not None:
        folders = folders.filter(pk__in=only)
    for folder in folders:
        group = disk.groups.get(folder.relative_path.casefold())
        if folder.relative_path.count("/") != 1 or (group and group.loose):
            loose += 1
            continue
        if not disk.checked(folder.relative_path):
            group = None
        row = _row(drive, root, folder, group, update)
        if row is None:
            standard += 1
        else:
            rows.append(row)
    return {"rows": rows, "standard": standard, "loose": loose}


def preview(drive, update=False):
    """What would be renamed. Changes nothing on the disk."""
    root = library_path(drive)
    if _lock.acquire(blocking=False):
        try:
            recover(drive, root)
        finally:
            _lock.release()
    return _plan(drive, root, update)


# ---------------------------------------------------------------- database

def _is_wrap(op):
    """A "move" of a whole title folder, not of one file inside it."""
    return op.kind == "move" and op.source.count("/") == 1


@transaction.atomic
def _follow(op, root, undo=False):
    """Point the records at where the folder is now, and set the status."""
    if op.kind != "mkdir":
        source, target = (op.target, op.source) if undo else (op.source, op.target)
        for record in MediaFile.objects.filter(
                Q(relative_path__iexact=source)
                | Q(relative_path__istartswith=source + "/"), hard_drive=op.drive):
            record.relative_path = target + record.relative_path[len(source):]
            record.file_path = _full(root, record.relative_path)
            record.save(update_fields=["relative_path", "file_path", "updated_at"])
        folder = op.folder
        if folder is not None:
            folder.refresh_from_db()
            new = None
            if _is_wrap(op):  # a season moved into its title folder
                new = op.source if undo else op.target.rpartition("/")[0]
            elif folder.relative_path.casefold() == source.casefold():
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
    if op.kind == "mkdir":
        path = _disk(root, op.source)
        os.rmdir(path)  # only ever an empty folder
        _record(op, root, lambda: os.mkdir(path), undo=True)
        return
    if not _there(root, op.target):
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
    for made in FileOperation.objects.filter(drive=drive, kind="mkdir", status="done"):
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


def _run(drive, root, batch, row):
    folder = MediaFolder.objects.get(pk=row["folder"])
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
        newest = max(o.pk for o in ops)
        for op in ops.filter(status="done").order_by("-id"):
            if op.folder_id in stuck:
                continue
            # A season folder an undo had to leave behind does not count.
            if op.folder_id and FileOperation.objects.filter(
                    folder_id=op.folder_id, status="done", pk__gt=newest,
            ).exclude(kind="mkdir").exists():
                stuck.add(op.folder_id)
                errors.append(f"{op.target or op.source}: undo the newer batch first.")
                continue
            try:
                _revert(op, root)
                undone += 1
            except OSError as exc:
                op.error = _why(exc)
                op.save(update_fields=["error", "updated_at"])
                # A season folder that got new files is left, and a file that
                # is gone cannot come back: the rest is still undone.
                inside = op.source.count("/") > 1
                gone = op.kind == "move" and isinstance(exc, FileNotFoundError)
                if not (inside and (op.kind == "mkdir" or gone)):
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
