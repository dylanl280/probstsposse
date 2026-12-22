"""Checks the season data that is about to go live, so a mistyped pick is caught in the pull request."""

import json
import unittest
from pathlib import Path

DATA = Path(__file__).parent.parent / "data"


class DraftTests(unittest.TestCase):
    def test_every_pick_is_a_castaway(self):
        cast, draft = (json.loads((DATA / f"{name}.json").read_text(encoding="utf-8")) for name in ("castaways", "draft"))
        ids = {castaway["id"] for castaway in cast["castaways"]}
        for player in draft["players"]:
            with self.subTest(player["name"]):
                self.assertEqual(set(player["finalThree"]) - ids, set(), "not in data/castaways.json")
                self.assertIn(player["winner"], player["finalThree"])


if __name__ == "__main__":
    unittest.main()
