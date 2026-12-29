import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from core import access, playlist_export as pe


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.cfg = {"url": "http://example.invalid", "token": "test-only",
                    "plex_root": "/plex", "host_root": "/music"}
        self.catalog = [{"ratingKey": "1", "title": "Mix", "playlistType": "audio"},
                        {"ratingKey": "2", "title": "Mix", "playlistType": "audio", "smart": True},
                        {"ratingKey": "3", "title": "Film", "playlistType": "video"}]
        track = {"type": "track", "ratingKey": "4", "title": 'One, "two"', "duration": 61000,
                 "grandparentTitle": "Björk", "parentTitle": "=1+1",
                 "Media": [{"Part": [{"file": "/plex/a.flac"}]}]}
        self.tracks = [track, track, {"type": "track", "title": "Missing"}]
        pages = patch.object(pe, "_pages", side_effect=self.pages)
        pages.start()
        self.addCleanup(pages.stop)

    def pages(self, config, path, params=None):
        return self.catalog if path == "/playlists" else self.tracks

    def export(self, fmt, **kwargs):
        return pe.export(self.cfg, {"format": fmt, "playlist_ids": ["1"], **kwargs})

    def test_m3u(self):
        for fmt, mode, path in (("m3u", "relative", "./a.flac"), ("m3u8", "host", "/music/a.flac")):
            name, _, payload, count, skipped = self.export(fmt, paths=mode)
            self.assertEqual((name, count, skipped), ("Mix."+fmt, 2, 1))
            self.assertEqual(payload.decode(), "#EXTM3U\n" + ('#EXTINF:61,Björk - One, "two"\n'+path+'\n')*2)

    def test_csv(self):
        rows = list(csv.reader(io.StringIO(self.export("csv")[2].decode("utf-8-sig"))))
        self.assertNotIn("path", rows[0])
        self.assertEqual(rows[1], ["1", "Björk", 'One, "two"', "'=1+1", "61", "4"])
        self.assertEqual(len(rows), 4)

    def test_text_and_json(self):
        self.assertEqual(self.export("txt")[2].decode().splitlines(), ['Björk - One, "two"']*2+["Missing"])
        doc = json.loads(self.export("json", paths="plex")[2])
        self.assertEqual(doc["tracks"][0]["path"], "/plex/a.flac")
        self.assertEqual(doc["tracks"][2]["path"], "")

    def test_zip_preserves_smart_playlist_with_same_title(self):
        _, _, data, count, _ = self.export("txt", playlist_ids=["1","2"])
        self.assertEqual(count, 6)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertEqual(archive.namelist(), ["Mix.txt", "Mix (2).txt"])

    def test_invalid_inputs(self):
        for fmt, keys in (("invalid", ["1"]), ("txt", []), ("m3u", ["3"]), ("csv", ["../"])):
            with self.assertRaises(ValueError):
                self.export(fmt, playlist_ids=keys)


class AccountTests(unittest.TestCase):
    def test_password_change(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(access, "DATA_DIR", Path(folder)), \
                patch.object(access, "SESSIONS", {}), patch.object(access, "ATTEMPTS", []):
            with self.assertRaises(ValueError):
                access.sign_in({"name": "admin", "password": "12345"}, True, True)
            old = access.sign_in({"name": "admin", "password": "123456"}, True, True)
            with self.assertRaises(ValueError):
                access.change_password({"current": "incorrect", "password": "654321"})
            self.assertIn(old, access.SESSIONS)
            new = access.change_password({"current": "123456", "password": "654321"})
            self.assertNotIn(old, access.SESSIONS)
            self.assertIn(new, access.SESSIONS)
            access.sign_in({"name": "admin", "password": "654321"}, False, True)
