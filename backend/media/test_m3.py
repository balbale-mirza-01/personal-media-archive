"""M3: volumes and the drive registry."""
import json
import os
import shutil
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from . import volumes
from .ingest import _link_drive
from .models import HardDrive, MediaFile, MediaItem


class FakeKernel32:
    """C: fixed, D: CD, E: removable, F: empty card reader."""

    drives = {"C:\\": (3, "System", 0x0A1B2C3D), "D:\\": (5, "Disc", 1),
              "E:\\": (2, "HDD1", 0xFFFF0001), "F:\\": (2, None, 0)}

    def __init__(self):
        self.error_modes = []

    def SetThreadErrorMode(self, mode, old):
        self.error_modes.append(mode)

    def GetLogicalDrives(self):
        return 0b111100

    def GetDriveTypeW(self, root):
        return self.drives[root][0]

    def GetVolumeInformationW(self, root, label, size, serial, *rest):
        _, name, number = self.drives[root]
        if name is None:
            return 0
        label.value = name
        serial._obj.value = number
        return 1


class WindowsVolumeTests(SimpleTestCase):
    def test_letters_labels_and_serials(self):
        kernel32 = FakeKernel32()
        found = volumes.windows_volumes(kernel32)
        self.assertEqual(
            [(v.root, v.serial, v.label, v.kind) for v in found],
            [("C:\\", "0A1B2C3D", "System", "fixed"),
             ("E:\\", "FFFF0001", "HDD1", "removable")])
        self.assertEqual(kernel32.error_modes, [1, 0])  # set, then restored


class RegistryTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user("u", password="p"))
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        for folder in ("e/Media/Movies", "e/Media/Series", "e/Other", "e/$RECYCLE.BIN",
                       "c/Movies"):
            (self.tmp / folder).mkdir(parents=True)
        self.list_file = self.tmp / "volumes.json"
        self.plug(e=("AAAA0001", "e"), c=("CCCC0001", "c"))
        env = mock.patch.dict(os.environ, {"MEDIA_FAKE_VOLUMES": str(self.list_file)})
        env.start()
        self.addCleanup(env.stop)

    def plug(self, **disks):
        self.list_file.write_text(json.dumps([
            {"root": str(self.tmp / folder), "serial": serial, "label": name.upper()}
            for name, (serial, folder) in disks.items()]))

    def post(self, url, **data):
        return self.client.post(f"/api/hard-drives/{url}", data, format="json")

    def register(self, label="HDD1", serial="AAAA0001", root="Media"):
        return self.post("register/", label=label, volume_serial=serial, library_root=root)

    def test_volumes_and_browsing(self):
        rows = self.client.get("/api/hard-drives/volumes/").json()
        self.assertEqual([r["serial"] for r in rows], ["AAAA0001", "CCCC0001"])
        top = self.client.get("/api/hard-drives/browse/?serial=AAAA0001").json()
        self.assertEqual((top["folders"], top["library_folders"], top["parent"]),
                         (["Media", "Other"], [], None))
        inside = self.client.get(
            "/api/hard-drives/browse/?serial=AAAA0001&path=Media").json()
        self.assertEqual((inside["library_folders"], inside["parent"]),
                         (["Movies", "Series"], ""))

    def test_paths_cannot_leave_the_volume(self):
        for path in ("..", "Media/../..", "C:/x"):
            response = self.client.get(
                "/api/hard-drives/browse/", {"serial": "AAAA0001", "path": path})
            self.assertEqual(response.status_code, 400, path)
            self.assertEqual(self.register(root=path).status_code, 400, path)

    def test_register(self):
        response = self.register(root="\\Media\\")
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()
        self.assertEqual(
            (data["library_root"], data["volume_label"], data["is_connected"]),
            ("Media", "E", True))
        self.assertGreater(data["total_size_gb"], 0)

    def test_register_refusals(self):
        self.register()
        cases = {"same label": self.register(serial="CCCC0001", root=""),
                 "no Movies or Series": self.register("B", root="Other"),
                 "parent of a library": self.register("B", root=""),
                 "same folder, other case": self.register("B", root="media"),
                 "not connected": self.register("B", serial="0000")}
        for name, response in cases.items():
            self.assertEqual(response.status_code, 400, name)
        self.assertEqual(HardDrive.objects.count(), 1)

    def test_new_letter_is_recognised_and_unplugged_is_shown(self):
        self.register()
        shutil.move(self.tmp / "e", self.tmp / "g")  # same serial, new "letter"
        self.plug(g=("AAAA0001", "g"))
        drive = self.post("refresh/").json()[0]
        self.assertTrue(drive["is_connected"])
        self.assertEqual(drive["mount_path"], str(self.tmp / "g" / "Media"))
        self.plug()
        drive = self.post("refresh/").json()[0]
        self.assertEqual((drive["is_connected"], drive["mount_path"]), (False, ""))
        self.assertGreater(drive["total_size_gb"], 0)  # last known size stays

    def test_existing_drive_is_connected_to_its_folder(self):
        drive = HardDrive.objects.create(label="LAPTOP", mount_path="/old", is_connected=True)
        self.assertFalse(self.post("refresh/").json()[0]["is_connected"])
        response = self.post(f"{drive.pk}/bind/", volume_serial="CCCC0001", library_root="")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["label"], "LAPTOP")

    def test_volume_fields_cannot_be_typed_in(self):
        drive = HardDrive.objects.create(label="X")
        self.client.patch(f"/api/hard-drives/{drive.pk}/",
                          {"volume_serial": "1", "mount_path": "/", "name": "n"},
                          format="json")
        drive.refresh_from_db()
        self.assertEqual((drive.volume_serial, drive.mount_path, drive.name), ("", "", "n"))

    def test_remove_keeps_the_files_of_titles(self):
        pk = self.register().json()["id"]
        item = MediaItem.objects.create(imdb_id="tt0000001", title_en="One")
        MediaFile.objects.create(media_item=item, hard_drive_id=pk, file_path="x")
        self.assertEqual(self.client.delete(f"/api/hard-drives/{pk}/").status_code, 204)
        self.assertIsNone(MediaFile.objects.get().hard_drive)

    def test_other_computers_are_refused(self):
        for extra in ({"REMOTE_ADDR": "192.168.1.5"},
                      {"HTTP_X_FORWARDED_FOR": "192.168.1.5"},
                      {"HTTP_X_FORWARDED_FOR": "127.0.0.1, 192.168.1.5"}):
            response = self.client.get("/api/hard-drives/volumes/", **extra)
            self.assertEqual(response.status_code, 403, extra)
        for address in ("::1", "::ffff:127.0.0.1"):
            response = self.client.get(
                "/api/hard-drives/volumes/", HTTP_X_FORWARDED_FOR=address)
            self.assertEqual(response.status_code, 200, address)

    def test_files_are_linked_to_a_drive_registered_at_its_root(self):
        # The root of the drive the temp folder is on: on Windows that need not
        # be the drive the project is on.
        HardDrive.objects.create(label="R", mount_path=self.tmp.anchor)
        self.assertEqual(_link_drive(str(self.tmp / "a.mkv")).label, "R")
