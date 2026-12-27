"""M7: tying series files to episodes. IMDb is faked."""
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from . import fetch_queue, library_scan, match_queue
from .episodes import link_series, span
from .models import Episode, HardDrive, MediaFile, MediaFolder, MediaItem, Season
from .testing_imdb import FakeImdbMixin

BAD = "tt0903747"


class EpisodeTests(FakeImdbMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user("u", password="p"))
        self.drive = HardDrive.objects.create(label="HDD1", volume_serial="AAAA0001")
        self.item = MediaItem.objects.create(
            imdb_id=BAD, title_en="Breaking Bad", media_type="series")
        self.s1 = self.season(1)
        self.s2 = self.season(2)

    def season(self, number):
        return Season.objects.create(
            media_item=self.item, season_number=number, title=f"Season {number}")

    def file(self, name, season, episode, last=None, item=True, **extra):
        path = f"Series/Breaking Bad/{name}.mkv"
        return MediaFile.objects.create(
            media_item=self.item if item else None, hard_drive=self.drive,
            file_name=f"{name}.mkv", file_path=path, relative_path=path,
            season_number=season, episode_number=episode,
            last_episode_number=last, **extra)

    def numbers(self, season):
        return list(season.episodes.order_by("episode_number")
                    .values_list("episode_number", flat=True))

    def fetch(self, season, *episodes):
        self.episodes[(BAD, str(season.season_number))] = [
            {"episode": n, "season": season.season_number} for n in episodes]
        response = self.client.post(f"/api/seasons/{season.pk}/fetch-episodes/")
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def assign(self, file, expected=200, **data):
        response = self.client.post(
            f"/api/media-items/{self.item.pk}/assign-file/",
            {"file": file.pk, **data}, format="json")
        self.assertEqual(response.status_code, expected, response.data)
        file.refresh_from_db()
        return response.data

    def linked(self, file):
        file.refresh_from_db()
        return file.episode and file.episode.episode_number

    def test_span(self):
        self.assertEqual(list(span(3, None)), [3])
        self.assertEqual(list(span(3, 4)), [3, 4])
        self.assertEqual(list(span(3, 2)), [3])
        self.assertEqual(list(span(1, 500)), [1])

    def test_unfetched_season_gets_only_the_users_episodes(self):
        one = self.file("a", 1, 2)
        double = self.file("b", 1, 4, 5)
        self.assertEqual(link_series(self.item), 2)
        self.assertEqual(self.numbers(self.s1), [2, 4, 5])
        self.assertEqual(self.numbers(self.s2), [])
        self.assertEqual((self.linked(one), self.linked(double)), (2, 4))
        self.assertEqual(Episode.objects.get(season=self.s1, episode_number=5).title,
                         "Episode 5")
        self.s1.refresh_from_db()
        self.assertEqual(self.s1.episode_count, 3)
        self.assertEqual(link_series(self.item), 0)  # nothing twice
        self.assertEqual(Episode.objects.count(), 3)

    def test_fetching_later_keeps_the_links(self):
        file = self.file("a", 1, 2)
        link_series(self.item)
        episode = file.__class__.objects.get(pk=file.pk).episode
        Episode.objects.filter(pk=episode.pk).update(watch_status="watched")
        data = self.fetch(self.s1, 1, 2, 3)
        self.assertEqual(self.numbers(self.s1), [1, 2, 3])
        file.refresh_from_db()
        self.assertEqual((file.episode_id, file.episode.title, file.episode.watch_status),
                         (episode.pk, "Ep 2", "watched"))
        self.assertEqual(data["files"][0]["episode"], episode.pk)

    def test_fetched_season_gets_no_extra_episodes(self):
        known = self.file("a", 1, 2)
        extra = self.file("b", 1, 9)
        self.fetch(self.s1, 1, 2, 3)
        self.assertEqual(self.numbers(self.s1), [1, 2, 3])
        self.assertEqual((self.linked(known), self.linked(extra)), (2, None))

    def test_unknown_season_and_season_less_files(self):
        unlisted = self.file("a", 7, 1)
        no_season = self.file("b", None, 1)
        self.assertEqual(link_series(self.item), 0)  # two seasons: unclear
        self.assertFalse(Season.objects.filter(season_number=7).exists())
        self.s2.delete()
        self.assertEqual(link_series(self.item), 1)
        no_season.refresh_from_db()
        self.assertEqual((no_season.season_number, self.linked(no_season)), (1, 1))
        self.assertIsNone(self.linked(unlisted))

    def test_hand_status_is_not_reset(self):
        MediaItem.objects.filter(pk=self.item.pk).update(watch_status="watched")
        self.file("a", 1, 1)
        link_series(MediaItem.objects.get(pk=self.item.pk))
        self.assertEqual(MediaItem.objects.get(pk=self.item.pk).watch_status, "watched")

    def test_a_linked_folder_ties_its_files(self):
        folder = MediaFolder.objects.create(
            drive=self.drive, relative_path="Series/Breaking Bad", kind="series",
            state="new")
        file = self.file("a", 2, 3, item=False, folder=folder)
        match_queue._set_match(folder, BAD)
        self.assertEqual(self.linked(file), 3)

    def test_new_season_from_the_season_list(self):
        file = self.file("a", 3, 1)
        link_series(self.item)
        response = self.client.post(f"/api/media-items/{self.item.pk}/refresh-seasons/")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.linked(file), 1)

    def test_assign_by_hand(self):
        file = self.file("odd", None, None)
        data = self.assign(file, season=self.s1.pk, episode=2, last_episode=3)
        self.assertEqual(self.numbers(self.s1), [2, 3])
        self.assertEqual((file.season_number, file.episode_number,
                          file.last_episode_number, file.episode_by_hand),
                         (1, 2, 3, True))
        self.assertEqual(data["files"][0]["episode_number"], 2)
        # Moving it removes the placeholders it no longer needs.
        self.assign(file, season=self.s2.pk, episode=1)
        self.assertEqual((self.numbers(self.s1), self.numbers(self.s2)), ([], [1]))
        self.assign(file, clear=True)
        self.assertEqual((file.episode, file.episode_number), (None, None))
        self.assertEqual(self.numbers(self.s2), [])

    def test_assigning_updates_counts_and_status(self):
        watched = self.file("a", 1, 1)
        link_series(self.item)
        watched.refresh_from_db()
        Episode.objects.filter(pk=watched.episode_id).update(watch_status="watched")
        Season.objects.filter(pk=self.s1.pk).update(watched_count=1)
        MediaItem.objects.filter(pk=self.item.pk).update(watch_status="watched")
        data = self.assign(self.file("odd", None, None), season=self.s1.pk, episode=2)
        self.assertEqual(data["watch_status"], "watching")
        self.s1.refresh_from_db()
        self.assertEqual(self.s1.episode_count, 2)

    def test_hand_choice_survives_the_title_being_added_again(self):
        folder = MediaFolder.objects.create(
            drive=self.drive, relative_path="Series/Breaking Bad", kind="series")
        file = self.file("odd", None, None, folder=folder)
        self.assign(file, season=self.s1.pk, episode=2)
        self.item.delete()
        item = MediaItem.objects.create(
            imdb_id=BAD, title_en="Breaking Bad", media_type="series")
        Season.objects.create(media_item=item, season_number=1)
        MediaFile.objects.filter(pk=file.pk).update(media_item=item)
        self.assertEqual(link_series(item), 1)
        self.assertEqual(self.linked(file), 2)

    def test_prune_keeps_what_is_used_or_touched(self):
        file = self.file("a", 1, 1, 3)
        other = self.file("b", 1, 2)
        link_series(self.item)
        Episode.objects.filter(season=self.s1, episode_number=3).update(
            personal_rating=7)
        self.assign(file, clear=True)
        self.assertEqual(self.numbers(self.s1), [2, 3])
        self.assertEqual(self.linked(other), 2)

    def test_removed_choice_stays_removed(self):
        file = self.file("a", 1, 1)
        link_series(self.item)
        self.assign(file, clear=True)
        self.assertEqual(link_series(self.item), 0)

    def test_assign_refuses_bad_input(self):
        file = self.file("a", None, None)
        self.fetch(self.s1, 1, 2)
        self.assertIn("no episode 5", self.assign(file, 400, season=self.s1.pk,
                                                  episode=5)["error"])
        self.assign(file, 400, season=self.s2.pk, episode="x")
        self.assign(file, 400, season=self.s2.pk, episode=-1)
        self.assign(file, 400, season=self.s2.pk, episode=2, last_episode=1)
        self.assign(file, 400, season=999999, episode=1)
        other = MediaItem.objects.create(imdb_id="tt0000009", title_en="Other",
                                         media_type="series")
        foreign = self.file("c", None, None, item=False)
        MediaFile.objects.filter(pk=foreign.pk).update(media_item=other)
        self.assign(foreign, 400, season=self.s2.pk, episode=1)
        self.assertFalse(file.episode_by_hand)

    def test_unlink_removes_the_placeholders(self):
        folder = MediaFolder.objects.create(
            drive=self.drive, relative_path="Series/Breaking Bad", kind="series",
            state="linked", media_item=self.item, imdb_id=BAD)
        read = self.file("Show.S01E02", 1, 2, folder=folder)
        chosen = self.file("odd", None, None, folder=folder)
        link_series(self.item)
        self.assign(chosen, season=self.s2.pk, episode=4)
        fetch_queue.unlink(folder)
        self.assertEqual(Episode.objects.count(), 0)
        read.refresh_from_db()
        chosen.refresh_from_db()
        self.assertEqual((read.episode_number, read.media_item), (2, None))
        self.assertEqual((chosen.episode_number, chosen.episode_by_hand), (None, False))

    def test_reread_numbers(self):
        file = MediaFile(relative_path="Series/Show/S02/05 - Pilot.mkv")
        library_scan.reread_numbers(file, "series")
        self.assertEqual((file.season_number, file.episode_number), (2, 5))

    def test_command_lists_then_applies(self):
        self.file("a", 1, 1)
        self.file("b", None, None)
        out = StringIO()
        call_command("link_episodes", stdout=out)
        self.assertIn("1 file(s) would be tied, 1 left unassigned", out.getvalue())
        self.assertEqual(Episode.objects.count(), 0)
        self.assertFalse(MediaFile.objects.exclude(episode=None).exists())
        out = StringIO()
        call_command("link_episodes", "--apply", stdout=out)
        self.assertIn("Tied 1 file(s); 1 unassigned.", out.getvalue())
        self.assertEqual(Episode.objects.count(), 1)
