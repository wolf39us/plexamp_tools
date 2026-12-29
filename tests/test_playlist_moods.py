import unittest
from unittest.mock import patch
from core import playlist_moods as pm


def container(items, **extra):
    return {"MediaContainer": {"Metadata": items, **extra}}


class PlaylistMoodTests(unittest.TestCase):
    def test_only_regular_audio_playlists(self):
        items = [
            {"ratingKey": "1", "title": "Road", "playlistType": "audio", "smart": False},
            {"ratingKey": "2", "playlistType": "audio", "smart": True},
            {"ratingKey": "3", "playlistType": "video", "smart": False},
            {"ratingKey": "4", "playlistType": "audio"},
            {"ratingKey": "5", "playlistType": "audio", "smart": False, "radio": True},
        ]
        with patch.object(pm, "_request", return_value=container(items, totalSize=5)):
            self.assertEqual([p["id"] for p in pm.list_playlists({})], ["1"])

    def test_playlist_rechecked_and_tracks_deduplicated(self):
        regular = {"playlistType": "audio", "smart": 0}
        items = [{"type": "track", "ratingKey": "11", "title": "Song"},
                 {"type": "track", "ratingKey": "11"},
                 {"type": "track", "ratingKey": "12", "sourceURI": "remote"},
                 {"type": "movie", "ratingKey": "13"}]
        with patch.object(pm, "_request", side_effect=[container([regular]), container(items, totalSize=4)]):
            self.assertEqual([t["id"] for t in pm.playlist_tracks({}, "1")], ["11"])
        with patch.object(pm, "_request", return_value=container([{"playlistType": "audio", "smart": 1}])):
            with self.assertRaises(ValueError):
                pm.playlist_tracks({}, "1")

    def test_pagination(self):
        with patch.object(pm, "_request", side_effect=[
            container([{"ratingKey": "1"}], totalSize=2),
            container([{"ratingKey": "2"}], totalSize=2)
        ]) as request:
            self.assertEqual(len(list(pm._pages({}, "/playlists"))), 2)
            self.assertEqual(request.call_args.args[2]["X-Plex-Container-Start"], 1)

    def test_mood_validation_and_edit_params(self):
        self.assertEqual(pm.clean_moods([" Chill ", "chill", "Night"]), ["Chill", "Night"])
        with self.assertRaises(ValueError):
            pm.clean_moods([""])
        with patch.object(pm, "_request") as request:
            pm.set_track_moods({}, "12", "5", ["Chill", "Night"])
            request.assert_called_once_with({}, "/library/sections/5/all", {
                "type": 10, "id": "12", "mood.locked": 1,
                "mood[0].tag.tag": "Chill", "mood[1].tag.tag": "Night"
            }, method="PUT")

    def test_track_section_and_moods(self):
        item = {"type": "track", "ratingKey": "12", "Mood": [{"tag": "Chill"}]}
        with patch.object(pm, "_request", return_value=container([item], librarySectionID=5)):
            track, section = pm.read_track({}, "12")
            self.assertEqual(section, "5")
            self.assertEqual(pm.track_moods(track), ["Chill"])
        with self.assertRaises(ValueError):
            pm._id("../12")


if __name__ == "__main__":
    unittest.main()
