import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch
from core import plex_duplicate_refresh as dr


class DuplicateRefreshTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        storage = patch.object(dr, "get_abs_path", side_effect=lambda path: base / path)
        storage.start()
        self.addCleanup(storage.stop)
        self.root = base / "music"
        self.archive = base / "music.archive"
        self.src = self.root / "Artist" / "1999 - Album"
        self.src.mkdir(parents=True)
        (self.src / "song.flac").write_text("audio")
        self.journal = base / "state" / "pending.json"
        self.config = {"host_root": str(self.root), "duplicate_archive": str(self.archive),
                       "url": "http://plex.test", "token": "test", "section_id": 5}
        self.key = ("artist", "album")
        self.rel = "Artist/1999 - Album"

    def test_scan_and_pagination(self):
        pages = [
            {"MediaContainer": {"totalSize": 2, "Metadata": [
                {"type": "album", "parentTitle": "ARTIST", "title": "Album"}]}},
            {"MediaContainer": {"totalSize": 2, "Metadata": [
                {"type": "album", "parentTitle": "Artist", "title": " album "}]}}
        ]
        with patch.object(dr, "_request", side_effect=[json.dumps(p).encode() for p in pages]) as req:
            result = dr.scan(self.config)
        self.assertEqual(result["candidates"][0]["relative"], self.rel)
        self.assertEqual(result["candidates"][0]["count"], 2)
        self.assertEqual(req.call_args.args[2]["X-Plex-Container-Start"], 1)

    def test_ignored_releases(self):
        folders = [f"Weezer/{year} - Weezer" for year in (1994, 2001, 2008)]
        for name in folders:
            (self.root / name).mkdir(parents=True)
        with patch.object(dr, "album_counts", return_value=Counter({("weezer", "weezer"): 3})):
            dr.ignored_folders(self.config, folders)
            self.assertEqual(dr.ignored_folders(dict(self.config)), folders)
            self.assertEqual(dr.ignored_folders(dict(self.config, section_id=9)), [])
            self.assertFalse(dr.scan(self.config)["candidates"])
            self.assertEqual(dr.fix_one(self.config, folders[1], self.journal)[0], "skipped")
            self.assertFalse(self.archive.exists())
            dr.ignored_folders(self.config, [folders[1]], ignore=False)
            self.assertEqual(dr.scan(self.config)["candidates"][0]["matching_folders"], 3)
            self.assertEqual([r["relative"] for r in dr.scan(self.config)["candidates"]], [folders[1]])
            self.assertEqual(dr.ignored_folders(self.config), folders[::2])

    def test_invalid_ignore_is_atomic(self):
        with self.assertRaises(ValueError):
            dr.ignored_folders(self.config, [self.rel, "../bad"])
        self.assertEqual(dr.ignored_folders(self.config), [])

    def test_artist_and_title_mapping(self):
        pairs = [("The Offspring", "Americana", "Offspring, The/1998 - Americana"),
                 ("Sublime", "40 oz. to Freedom", "Sublime/1992 - 40 oz to Freedom"),
                 ("Flo Rida", "R.O.O.T.S.", "Flo Rida/2009 - ROOTS"),
                 ("Steve Miller Band", "Book of Dreams", "Steve Miller Band, The/1977 - Book of Dreams")]
        counts = Counter()
        for artist, title, folder in pairs:
            counts[dr.album_key(artist, title)] = 2
            (self.root / folder).mkdir(parents=True)
        with patch.object(dr, "album_counts", return_value=counts), patch.object(dr, "refresh"), \
             patch.object(dr, "_wait_count", side_effect=[(True, 0), (True, 1)]) as wait:
            self.assertEqual({r["relative"] for r in dr.scan(self.config)["candidates"]}, {r[2] for r in pairs})
            self.assertEqual(dr.fix_one(self.config, pairs[0][2], self.journal)[0], "success")
            self.assertEqual(wait.call_args.args[1], ("the offspring", "americana"))

    def test_success_restores(self):
        with patch.object(dr, "album_counts", return_value=Counter({self.key: 2})), \
             patch.object(dr, "refresh") as refresh, \
             patch.object(dr, "_wait_count", side_effect=[(True, 0), (True, 1)]):
            self.assertEqual(dr.fix_one(self.config, self.rel, self.journal)[0], "success")
        self.assertTrue((self.src / "song.flac").is_file())
        self.assertFalse(self.journal.exists())
        self.assertEqual(refresh.call_count, 2)

    def test_refresh_failure_restores(self):
        with patch.object(dr, "album_counts", return_value=Counter({self.key: 2})), \
             patch.object(dr, "refresh", side_effect=[RuntimeError("offline"), None]):
            with self.assertRaisesRegex(RuntimeError, "offline"):
                dr.fix_one(self.config, self.rel, self.journal)
        self.assertTrue(self.src.is_dir())
        self.assertFalse(self.journal.exists())

    def test_unverified_removal_restores_and_skips(self):
        with patch.object(dr, "album_counts", return_value=Counter({self.key: 2})), \
             patch.object(dr, "refresh"), patch.object(dr, "_wait_count", return_value=(False, 1)):
            self.assertEqual(dr.fix_one(self.config, self.rel, self.journal)[0], "skipped")
        self.assertTrue(self.src.is_dir())

    def test_recovery_and_conflict(self):
        root, archive = dr.paths(self.config)
        dest = archive / self.rel
        dest.parent.mkdir(parents=True)
        self.src.rename(dest)
        dr.write_journal(self.journal, root, archive, self.rel)
        self.src.mkdir()
        with self.assertRaisesRegex(ValueError, "conflict"):
            dr.recover(self.config, self.journal)
        self.src.rmdir()
        with patch.object(dr, "refresh"):
            dr.recover(self.config, self.journal)
        self.assertTrue(self.src.is_dir())
        self.assertFalse(self.journal.exists())

    def test_path_checks_and_existing_archive(self):
        root, archive = dr.paths(self.config)
        for relative in ("../outside", "/tmp/other", "Artist/../../outside"):
            with self.assertRaises(ValueError):
                dr.checked_paths(root, archive, relative)
        (root / "Link").symlink_to(root / "Artist", target_is_directory=True)
        with self.assertRaises(ValueError):
            dr.checked_paths(root, archive, "Link/1999 - Album")
        (archive / self.rel).mkdir(parents=True)
        with self.assertRaises(ValueError):
            dr.fix_one(self.config, self.rel, self.journal)
        self.assertTrue(self.src.is_dir())

    def test_invalid_plex_response_is_not_zero(self):
        with patch.object(dr, "_request", return_value=b'{}'):
            with self.assertRaises(ValueError):
                dr.album_counts(self.config)


if __name__ == "__main__":
    unittest.main()
