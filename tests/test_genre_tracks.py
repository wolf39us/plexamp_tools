import shutil
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from core import genre_tracks as gt


@unittest.skipUnless(gt.MutagenFile and shutil.which("ffmpeg"), "Mutagen and FFmpeg required")
class GenreTrackTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.music = self.base / "music"
        self.music.mkdir()
        self.db = self.base / "tracks.sqlite3"
        self.backups = self.base / "backups"
        self.config = {"music_dir": str(self.music), "plex": {
            "host_root": str(self.music), "plex_root": "/plex/music"}}
        self.rules = [{"source": "East Coast Hip Hop", "targets": ["Hip Hop", "Rap"]}]

    def tearDown(self):
        self.temp.cleanup()

    def make_track(self, ext):
        path = self.music / ("track" + ext)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
                        "-t", "0.1", str(path)], check=True)
        audio = gt.MutagenFile(str(path), easy=True)
        if audio.tags is None:
            audio.add_tags()
        audio["genre"] = ["East Coast Hip Hop"]
        audio["title"] = ["Test title"]
        audio.save()
        with closing(gt._db(self.db)) as conn, conn:
            conn.execute("INSERT INTO tracks VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (ext, "Track", "Artist", "Album", "/plex/music/" + path.name, str(path), "[]"))
        return path

    def page(self, rules=None, status="all"):
        return gt.track_page(self.db, self.config, rules or self.rules, 3, status=status)["tracks"]

    def approve(self, row):
        return gt.approve_tracks(self.db, self.config, self.rules, 3, [{
            "id": row["id"], "original": row["current"], "genres": row["proposed"]
        }])["results"][0]

    def test_approve_apply_revisit_and_restore(self):
        path = self.make_track(".flac")
        row = self.page()[0]
        self.assertEqual(row["proposed"], ["Hip Hop", "Rap"])
        self.assertEqual(self.approve(row)["status"], "approved")
        self.assertEqual(gt._read_genres(path), ["East Coast Hip Hop"])
        first = gt.apply_tracks(self.db, self.backups, self.config, self.rules, 3, [row["id"]])
        self.assertEqual(first["results"][0]["status"], "applied")
        self.assertEqual(self.page()[0]["status"], "updated")
        self.rules = [{"source": "East Coast Hip Hop", "targets": ["Hip Hop", "East Coast Rap"]}]
        row = self.page(status="mapping_changed")[0]
        self.assertEqual(row["source"], ["East Coast Hip Hop"])
        self.assertEqual(row["proposed"], ["Hip Hop", "East Coast Rap"])
        self.assertEqual(self.approve(row)["status"], "approved")
        second = gt.apply_tracks(self.db, self.backups, self.config, self.rules, 3, [row["id"]])
        self.assertEqual(gt._read_genres(path), ["Hip Hop", "East Coast Rap"])
        restored = gt.restore_batch(self.db, self.backups, self.config, second["batch"])
        self.assertEqual(restored["results"][0]["status"], "restored")
        self.assertEqual(gt._read_genres(path), ["Hip Hop", "Rap"])
        gt.restore_batch(self.db, self.backups, self.config, first["batch"])
        self.assertEqual(gt._read_genres(path), ["East Coast Hip Hop"])
        self.assertEqual(gt.MutagenFile(str(path), easy=True)["title"], ["Test title"])

    def test_stale_approval_and_external_change(self):
        path = self.make_track(".mp3")
        row = self.page()[0]
        self.approve(row)
        changed_rules = [{"source": "East Coast Hip Hop", "targets": ["Rap"]}]
        result = gt.apply_tracks(self.db, self.backups, self.config, changed_rules, 3, [row["id"]])
        self.assertEqual(result["results"][0]["status"], "error")
        audio = gt.MutagenFile(str(path), easy=True)
        audio["genre"] = ["External"]
        audio.save()
        self.assertEqual(self.page()[0]["status"], "external_change")
        gt.rebase_track(self.db, self.config, row["id"])
        self.assertEqual(self.page()[0]["source"], ["External"])

    def test_approval_respects_track_limit(self):
        self.make_track(".flac")
        row = self.page()[0]
        result = gt.approve_tracks(self.db, self.config, self.rules, 2, [{
            "id": row["id"], "original": row["current"], "genres": ["A", "B", "C"]
        }])
        self.assertEqual(result["results"][0]["status"], "error")
        self.assertEqual(self.page()[0]["status"], "needs_review")

    def test_m4a_and_unapproved_write(self):
        path = self.make_track(".m4a")
        row = self.page()[0]
        result = gt.apply_tracks(self.db, self.backups, self.config, self.rules, 3, [row["id"]])
        self.assertEqual(result["results"][0]["status"], "error")
        self.approve(row)
        result = gt.apply_tracks(self.db, self.backups, self.config, self.rules, 3, [row["id"]])
        self.assertEqual(result["results"][0]["status"], "applied")
        self.assertEqual(gt._read_genres(path), ["Hip Hop", "Rap"])

    def test_bulk_genre_only_restore_preserves_other_tags(self):
        paths = [self.make_track(".flac"), self.make_track(".mp3")]
        with patch.object(gt.shutil, "copy2", side_effect=AssertionError("Unexpected file copy")):
            result = gt.bulk_apply(self.db, self.backups, self.config, self.rules, 3)
            self.assertEqual(result["counts"]["applied"], 2)
            self.assertEqual(gt.list_backups(self.backups)[0]["count"], 2)
            audio = gt.MutagenFile(str(paths[0]), easy=True)
            audio["title"] = ["Edited title"]
            audio.save()
            restored = gt.restore_batch(self.db, self.backups, self.config, result["batch"])
            self.assertTrue(all(r["status"] == "restored" for r in restored["results"]))
        for path in paths:
            self.assertEqual(gt._read_genres(path), ["East Coast Hip Hop"])
        self.assertEqual(gt.MutagenFile(str(paths[0]), easy=True)["title"], ["Edited title"])

    def test_outside_path_is_not_mapped(self):
        self.assertIsNone(gt._local_path("/plex/music/../outside.flac", self.config))
        self.assertIsNone(gt._local_path("/elsewhere/track.flac", self.config))


if __name__ == "__main__":
    unittest.main()
