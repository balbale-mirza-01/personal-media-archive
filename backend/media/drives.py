"""Drive registry: which volume and folder each drive of the archive is."""
import os

from django.db import transaction

from . import volumes
from .models import HardDrive

LIBRARY_FOLDERS = ("Movies", "Series")
BYTES_PER_GB = 1024 ** 3  # what Windows calls a GB


class DriveError(ValueError):
    """A request the user can correct; the message is shown to them."""


def normalize_path(text):
    """A folder path relative to a volume root, with "/" and no "." or ".."."""
    parts = [p for p in str(text or "").replace("\\", "/").split("/") if p]
    if any(p in (".", "..") or ":" in p for p in parts):
        raise DriveError("Choose a folder inside the drive.")
    return "/".join(parts)


def folder_on(volume, path):
    return os.path.join(volume.root, *path.split("/")) if path else volume.root


def find_volume(serial, available=None):
    available = volumes.list_volumes() if available is None else available
    found = next((v for v in available if v.serial == serial), None)
    if found is None:
        raise DriveError("That drive is not connected.")
    return found


def library_folders(path):
    """Which of "Movies" and "Series" exist directly in ``path``."""
    return [name for name in LIBRARY_FOLDERS if os.path.isdir(os.path.join(path, name))]


def browse(serial, path):
    volume = find_volume(serial)
    path = normalize_path(path)
    full = folder_on(volume, path)
    try:
        with os.scandir(full) as entries:
            names = [e.name for e in entries
                     if not e.name.startswith(("$", "."))
                     and e.name != "System Volume Information" and e.is_dir()]
    except OSError as exc:
        raise DriveError(f"Cannot open that folder: {exc.strerror or exc}") from exc
    return {
        "path": path,
        "parent": path.rpartition("/")[0] if path else None,
        "full_path": full,
        "folders": sorted(names, key=str.casefold),
        "library_folders": library_folders(full),
    }


def _overlaps(a, b):
    a, b = a.casefold(), b.casefold()  # Windows ignores case
    return not a or not b or a == b or a.startswith(b + "/") or b.startswith(a + "/")


@transaction.atomic
def bind(drive, serial, path):
    """Point ``drive`` (saved or new) at a folder of a connected volume."""
    volume = find_volume(serial)
    path = normalize_path(path)
    full = folder_on(volume, path)
    if not os.path.isdir(full):
        raise DriveError("That folder does not exist.")
    if not library_folders(full):
        raise DriveError('Choose the folder that contains "Movies" or "Series".')
    for other in HardDrive.objects.filter(volume_serial=serial).exclude(pk=drive.pk):
        if _overlaps(path, other.library_root):
            raise DriveError(f'"{other.label}" already covers that folder.')
    drive.volume_serial = serial
    drive.library_root = path
    _set_status(drive, volume)
    drive.save()
    return drive


def _set_status(drive, volume):
    """Copy what is true right now onto the drive (not saved)."""
    full = folder_on(volume, drive.library_root) if volume else ""
    drive.is_connected = bool(volume) and os.path.isdir(full)
    # Empty while away: its old letter may belong to another disk by now.
    drive.mount_path = full if drive.is_connected else ""
    if not drive.is_connected:
        return  # the last known label and sizes stay
    drive.volume_label = volume.label[:100]
    if volume.total_bytes is not None:
        drive.total_size_gb = round(volume.total_bytes / BYTES_PER_GB, 2)
        drive.free_size_gb = round(volume.free_bytes / BYTES_PER_GB, 2)


def refresh():
    """Update every drive's connected state, path and sizes."""
    available = volumes.list_volumes()
    for drive in HardDrive.objects.all():
        before = _snapshot(drive)
        if drive.volume_serial:
            matches = [v for v in available if v.serial == drive.volume_serial]
            # Cloned disks share a serial: prefer the one that has the folder.
            matches.sort(key=lambda v: not os.path.isdir(folder_on(v, drive.library_root)))
            _set_status(drive, matches[0] if matches else None)
        else:  # not set up yet: nothing to check
            drive.is_connected = False
        if _snapshot(drive) != before:
            drive.save()


def _snapshot(drive):
    return (drive.is_connected, drive.mount_path, drive.volume_label,
            drive.total_size_gb, drive.free_size_gb)
