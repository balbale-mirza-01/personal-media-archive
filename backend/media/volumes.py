"""The disk volumes this computer can see.

On Windows each volume has a drive letter, a label and a serial number. The
serial stays the same when Windows gives the disk another letter, so drives
are recognised by it.

Elsewhere (development and tests) the list comes from the JSON file named by
the MEDIA_FAKE_VOLUMES environment variable:
    [{"root": "/tmp/hdd1", "serial": "1A2B3C4D", "label": "HDD1"}]
"""
import ctypes
import json
import os
import shutil
import sys
from dataclasses import dataclass

# GetDriveTypeW results
REMOVABLE, FIXED, REMOTE, CDROM = 2, 3, 4, 5
KINDS = {REMOVABLE: "removable", FIXED: "fixed"}
SEM_FAILCRITICALERRORS = 1  # no "insert a disk" pop-up for empty card readers


@dataclass
class Volume:
    root: str  # "E:\\"
    serial: str  # "1A2B3C4D", as `vol E:` shows it without the dash
    label: str
    kind: str
    total_bytes: int | None = None
    free_bytes: int | None = None


def _sizes(root):
    try:
        usage = shutil.disk_usage(root)
    except OSError:
        return None, None
    return usage.total, usage.free


def windows_volumes(kernel32):
    """Local disks with a readable file system. CD and network drives are left out."""
    old_mode = ctypes.c_uint32()
    kernel32.SetThreadErrorMode(SEM_FAILCRITICALERRORS, ctypes.byref(old_mode))
    try:
        found = []
        mask = kernel32.GetLogicalDrives()
        for index in range(26):
            if not mask & (1 << index):
                continue
            root = f"{chr(ord('A') + index)}:\\"
            drive_type = kernel32.GetDriveTypeW(root)
            if drive_type not in KINDS:
                continue
            label = ctypes.create_unicode_buffer(261)
            serial = ctypes.c_uint32()
            ok = kernel32.GetVolumeInformationW(
                root, label, len(label), ctypes.byref(serial), None, None, None, 0)
            if not ok:  # empty reader, locked or unformatted volume
                continue
            total, free = _sizes(root)
            found.append(Volume(
                root, f"{serial.value:08X}", label.value, KINDS[drive_type], total, free))
        return found
    finally:
        kernel32.SetThreadErrorMode(old_mode.value, None)


def _fake_volumes(path):
    with open(path, encoding="utf-8") as handle:
        entries = json.load(handle)
    found = []
    for entry in entries:
        if os.path.isdir(entry["root"]):  # a removed folder is an unplugged disk
            total, free = _sizes(entry["root"])
            found.append(Volume(
                entry["root"], entry["serial"], entry.get("label", ""),
                entry.get("kind", "fixed"), total, free))
    return found


def list_volumes():
    fake = os.environ.get("MEDIA_FAKE_VOLUMES")
    if fake:
        return _fake_volumes(fake)
    if sys.platform == "win32":
        return windows_volumes(ctypes.WinDLL("kernel32"))
    return []
