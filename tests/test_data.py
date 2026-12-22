"""Checks the season data that is about to go live, and the saved drafts in the archive, so a
mistyped pick or a missing photo is caught in the pull request."""

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).parent.parent
DATA = ROOT / "data"
sys.path.insert(0, str(ROOT / "scripts"))

import check_seasons


class DraftTests(unittest.TestCase):
    def test_every_pick_is_a_castaway(self):
        cast, draft = (json.loads((DATA / f"{name}.json").read_text(encoding="utf-8")) for name in ("castaways", "draft"))
        ids = {castaway["id"] for castaway in cast["castaways"]}
        for player in draft["players"]:
            with self.subTest(player["name"]):
                self.assertEqual(set(player["finalThree"]) - ids, set(), "not in data/castaways.json")
                self.assertIn(player["winner"], player["finalThree"])


class ArchiveTests(unittest.TestCase):
    @staticmethod
    def check(root=ROOT):
        """Runs scripts/check_seasons.py and returns what it found wrong, or None."""
        with mock.patch.object(check_seasons, "ROOT", root), contextlib.redirect_stdout(io.StringIO()):
            try:
                check_seasons.main()
            except SystemExit as stop:
                return str(stop)

    def test_every_archived_season_is_complete(self):
        self.assertIsNone(self.check())

    def test_damage_is_noticed(self):
        def empty(name, key):
            def damage(root):
                path = root / name
                path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), key: []}), encoding="utf-8")
            return damage

        def rename_photo(root):
            photo = root / "images/seasons/51/castaways/jelly.jpg"
            photo.rename(photo.with_name("Jelly.jpg"))

        for damage, expected in ((empty("data/seasons.json", "seasons"), "the list of seasons is empty"),
                                 (empty("data/seasons/51/draft.json", "players"), "the list of players is empty"),
                                 (rename_photo, "missing images/seasons/51/castaways/jelly.jpg")):
            with self.subTest(expected), tempfile.TemporaryDirectory() as folder:
                root = Path(folder).resolve()
                for name in ("data", "images/seasons"):
                    shutil.copytree(ROOT / name, root / name)
                self.assertIsNone(self.check(root))
                damage(root)
                self.assertIn(expected, self.check(root))


if __name__ == "__main__":
    unittest.main()
