import sqlite3
from contextlib import closing
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from core import genre_collapser as gc


class GenreCollapserTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "catalog.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    def test_bulk_multi_target_preserves_subgenres(self):
        state = gc.save_rules(self.db, ["East Coast Hip Hop", "Hip-Hop"], ["Rap", "Hip Hop"])
        self.assertEqual(state["max_outputs"], 3)
        self.assertEqual(gc.collapse_genres(["east coast hip hop", "HIP-HOP", "Jazz Rap"], state["rules"]),
                         ["Rap", "Hip Hop", "Jazz Rap"])
        self.assertEqual(state["resolved_rules"]["Hip-Hop"], ["Rap", "Hip Hop"])

    def test_track_limit_is_independent_of_mapping_size(self):
        gc.save_rules(self.db, ["A"], ["B", "C", "D"])
        state = gc.set_limit(self.db, 2)
        self.assertEqual(state["max_outputs"], 2)
        self.assertEqual(gc.collapse_genres(["A"], state["rules"], 2), ["B", "C"])
        with self.assertRaises(ValueError):
            gc.set_limit(self.db, 0)
        with self.assertRaises(ValueError):
            gc.save_rules(self.db, ["A"], [str(n) for n in range(11)])
        self.assertEqual(gc.get_state(self.db)["rules"][0]["targets"], ["B", "C", "D"])

    def test_track_collapse_ranks_across_all_sources(self):
        rules = [
            {"source": "pop", "targets": ["Pop"]},
            {"source": "teen pop", "targets": ["Pop", "Teen Pop"]},
            {"source": "dance-pop", "targets": ["Pop", "Dance-Pop"]},
            {"source": "electronic", "targets": ["Electronic"]},
            {"source": "eurodance", "targets": ["Electronic", "Eurodance"]},
        ]
        details = gc.collapse_details(["pop", "teen pop", "dance-pop", "electronic", "eurodance"], rules, 3)
        self.assertEqual(details["genres"], ["Pop", "Teen Pop", "Electronic"])
        self.assertEqual(set(details["omitted"]), {"Dance-Pop", "Eurodance"})
        self.assertEqual(gc.collapse_genres(["pop", "teen pop", "dance-pop", "electronic", "eurodance"], rules, 2),
                         ["Pop", "Teen Pop"])

    def test_unknown_genres_compete_without_exceeding_limit(self):
        rules = [{"source": "regional rap", "targets": ["Hip Hop", "Rap"]},
                 {"source": "hip-hop", "targets": ["Hip Hop", "Rap"]}]
        details = gc.collapse_details(["Unknown", "regional rap", "hip-hop", "HIP-HOP"], rules, 2)
        self.assertEqual(details["genres"], ["Hip Hop", "Rap"])
        self.assertEqual(details["omitted"], ["Unknown"])

    def test_primary_and_subgenre_are_final_values(self):
        gc.save_rules(self.db, ["Hip Hop", "Rap", "East Coast Hip Hop"], ["Hip Hop", "Rap"])
        state = gc.get_state(self.db)
        self.assertEqual(gc.collapse_genres(["East Coast Hip Hop", "Rap", "Hip Hop", "Jazz"], state["rules"]),
                         ["Hip Hop", "Rap", "Jazz"])
        gc.delete_rule(self.db, "Rap")
        self.assertEqual(gc.collapse_genres(["East Coast Hip Hop"], gc.get_state(self.db)["rules"]),
                         ["Hip Hop", "Rap"])

    def test_seed_preserves_existing_edits(self):
        gc.save_rules(self.db, ["East Coast Hip Hop"], ["Custom", "Subgenre"])
        result = gc.import_seed(self.db)
        self.assertEqual(result["added"], 508)
        self.assertEqual(result["state"]["resolved_rules"]["East Coast Hip Hop"], ["Custom", "Subgenre"])
        self.assertEqual(gc.import_seed(self.db)["added"], 0)

    def test_seed_supports_a_smaller_track_limit(self):
        gc.set_limit(self.db, 1)
        state = gc.import_seed(self.db)["state"]
        self.assertEqual(len(state["rules"]), 509)
        self.assertEqual(gc.collapse_genres(["East Coast Hip Hop"], state["rules"], 1), ["Hip Hop"])

    def test_migrate_single_target_database(self):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("CREATE TABLE collapse_rules (source_key TEXT PRIMARY KEY, source TEXT NOT NULL, target TEXT NOT NULL)")
            conn.execute("INSERT INTO collapse_rules VALUES ('hip-hop', 'Hip-Hop', 'Rap')")
        state = gc.get_state(self.db)
        self.assertEqual(state["rules"], [{"source": "Hip-Hop", "targets": ["Rap"]}])

    def test_migrate_chained_rules_to_final_values(self):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("CREATE TABLE collapse_rules (source_key TEXT PRIMARY KEY, source TEXT NOT NULL, target TEXT NOT NULL)")
            conn.executemany("INSERT INTO collapse_rules VALUES (?, ?, ?)",
                             [("a", "A", "B"), ("b", "B", "C")])
        state = gc.get_state(self.db)
        self.assertEqual(state["resolved_rules"], {"A": ["C"], "B": ["C"]})

    def test_scan_includes_item_tags_and_pagination(self):
        def container(config, path, params=None):
            if path == "/library/sections":
                return {"Directory": [{"key": "1", "type": "artist", "title": "Music"},
                                      {"key": "2", "type": "movie", "title": "Movies"},
                                      {"key": "3", "type": "artist", "title": "Jazz"}]}
            if path.endswith("/genre"):
                return {"Directory": [{"title": "Rock"}]}
            if path == "/library/sections/1/all" and params["type"] == 10:
                start = params["X-Plex-Container-Start"]
                return {"Metadata": [{"ratingKey": str(start), "Genre": [{"tag": "Pop" if start == 0 else "Rare"}]}],
                        "totalSize": 2}
            if path == "/library/sections/3/all":
                return {"Metadata": [{"ratingKey": "5", "Genre": [{"tag": "Jazz"}]}]}
            return {"Metadata": []}
        with patch.object(gc, "_container", side_effect=container):
            state = gc.sync_catalog(self.db, {})
        self.assertEqual([g["name"] for g in state["genres"]], ["Jazz", "Pop", "Rare", "Rock"])
        with patch.object(gc, "fetch_catalog", side_effect=OSError("offline")):
            with self.assertRaises(OSError):
                gc.sync_catalog(self.db, {})
        self.assertEqual(len(gc.get_state(self.db)["genres"]), 4)

    def test_groups_include_all_targets(self):
        with gc._connect(self.db) as conn:
            conn.execute("INSERT INTO collapser_state VALUES (1, ?, 'now', '[]')",
                         ('[{"name":"East Coast Hip Hop","libraries":["Music"]}]',))
        state = gc.save_rules(self.db, ["East Coast Hip Hop"], ["Rap", "Hip Hop"])
        self.assertEqual([g["primary"] for g in state["groups"]], ["Rap"])
        self.assertEqual(state["groups"][0]["entries"],
                         [{"source": "East Coast Hip Hop", "subgenres": ["Hip Hop"]}])

    def test_unsupported_query_is_reported(self):
        def container(config, path, params=None):
            if path == "/library/sections":
                return {"Directory": [{"key": "1", "type": "artist", "title": "Music"}]}
            if path.endswith("/genre"):
                if params.get("type") == 10:
                    raise urllib.error.HTTPError("http://plex", 400, "unsupported", {}, None)
                return {"Directory": [{"title": "Rap"}]}
            return {"Metadata": []}
        with patch.object(gc, "_container", side_effect=container):
            result = gc.fetch_catalog({})
        self.assertEqual(len(result["warnings"]), 1)
        self.assertEqual(result["genres"][0]["name"], "Rap")

    def test_invalid_names_rejected(self):
        for source, targets in [([""], ["Rap"]), (["Hip-hop"], [""]), (["a\nb"], ["Rap"])]:
            with self.assertRaises(ValueError):
                gc.save_rules(self.db, source, targets)


if __name__ == "__main__":
    unittest.main()
