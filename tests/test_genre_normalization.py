import tempfile
import unittest
from pathlib import Path

from core.genre_collapser import save_rules, simplify_saved_rules
from core.genre_normalization import simplify_targets


class GenreNormalizationTests(unittest.TestCase):
    def test_known_aliases(self):
        cases = [
            (["Rock", "Garage Rock Revival"], ["Rock", "Garage Rock"]),
            (["Rock", "Glam Rock"], ["Rock", "Glam"]),
            (["Rock", "Gothic Rock"], ["Rock", "Gothic"]),
            (["Rock", "Progressive Rock"], ["Rock", "Progressive"]),
            (["Punk", "Post-Punk Revival"], ["Punk", "Post-Punk"]),
            (["Electronic", "Glitch Hop EDM"], ["Electronic", "Glitch Hop"]),
            (["R&B", "Rnb"], ["R&B"]),
            (["Country", "General"], ["Country"]),
            (["Rock", "Punk Rock"], ["Punk"]),
            (["Soul", "Funk"], ["Funk"]),
        ]
        for original, expected in cases:
            with self.subTest(original=original):
                self.assertEqual(simplify_targets(original), expected)
                self.assertEqual(simplify_targets(expected), expected)

    def test_distinct_styles_are_preserved(self):
        for targets in [["Metal", "Gothic Metal"], ["Rock", "Glam Metal"],
                        ["Electronic", "Electro House"], ["Jazz", "Jazz Fusion"]]:
            self.assertEqual(simplify_targets(targets), targets)

    def test_saved_sources_and_custom_labels_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / "catalog.sqlite3"
            save_rules(db, ["Garage Rock Revival"], ["Rock", "Garage Rock Revival"])
            save_rules(db, ["Custom"], ["Rock", "My Style"])
            result = simplify_saved_rules(db)
            self.assertEqual(result["changed"], 1)
            self.assertEqual(result["state"]["resolved_rules"]["Garage Rock Revival"], ["Rock", "Garage Rock"])
            self.assertEqual(result["state"]["resolved_rules"]["Custom"], ["Rock", "My Style"])
            self.assertEqual(simplify_saved_rules(db)["changed"], 0)


if __name__ == "__main__":
    unittest.main()
