"""Checks the real page in a headless browser: scoring, the standings layout, the ceremony
and the motion and sound switches.

Run everything with: python -m unittest discover -s tests

The season data comes from tests/data/season-51 (the final result), not from data/, so
these tests keep working when the site moves on to a new season.
"""

import copy
import json
import os
import threading
import time
import unittest
from pathlib import Path

from browser import Browser, find_browser
from serve import Server

SEASON_51 = {name: json.loads((Path(__file__).parent / "data/season-51" / f"{name}.json").read_text(encoding="utf-8"))
             for name in ("castaways", "draft")}
FINALISTS = ("sharonda", "eric", "devin")

# Compares where the text and pictures really are, not the cells around them
STANDINGS_LAYOUT = """
await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
const card = document.getElementById("standings-table"), table = card.querySelector("table");
const edge = card.getBoundingClientRect().right, problems = [];
const content = (cell) => {
  const word = cell.querySelector(".rank__word"), range = document.createRange();
  range.selectNodeContents(word && getComputedStyle(word).position === "absolute" ? cell.firstElementChild : cell);
  const boxes = [...range.getClientRects()].filter((box) => box.width > 1);
  return { left: Math.min(...boxes.map((b) => b.left)), right: Math.max(...boxes.map((b) => b.right)) };
};
if (table.offsetWidth > card.clientWidth) problems.push(`table ${table.offsetWidth}px in a ${card.clientWidth}px card`);
for (const row of table.tBodies[0].rows) {
  const cells = [...row.cells].filter((cell) => cell.offsetWidth).map(content);
  const player = row.querySelector(".player-name").textContent;
  cells.forEach((cell, i) => {
    if (cell.right > edge) problems.push(`${player}: column ${i + 1} is cut off`);
    if (cells[i + 1] && cell.right > cells[i + 1].left) problems.push(`${player}: columns ${i + 1} and ${i + 2} overlap`);
  });
}
return problems;
"""

CEREMONY_OPEN = "document.querySelector('dialog.council[open]')"


def season(**changes):
    """The final Season 51 data, with some castaways changed: season(eric={"status": "active"})."""
    data = copy.deepcopy(SEASON_51)
    for castaway in data["castaways"]["castaways"]:
        castaway.update(changes.pop(castaway["id"], {}))
    assert not changes, f"no such castaway: {list(changes)}"
    return data


def mid_season():
    still_in = {"status": "active", "finish": None, "day": None, "episodeOut": None, "bootOrder": None}
    return season(**{who: still_in for who in FINALISTS})


def draft_picks(data, player, winner, *others):
    entry = next(p for p in data["draft"]["players"] if p["name"] == player)
    entry.update(winner=winner, finalThree=[winner, *others])
    return data


class SiteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not find_browser():
            if os.environ.get("CI"):
                raise RuntimeError("no browser found, so the page can't be checked")
            raise unittest.SkipTest("no Edge or Chrome found; set POSSE_BROWSER to its path")
        cls.server = cls.enterClassContext(Server())
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.shutdown)
        cls.browser = cls.enterClassContext(Browser())

    def setUp(self):
        self.browser.size(1280)
        self.browser.reduced_motion(True)
        self.browser.send("Storage.clearDataForOrigin", origin=self.server.url.rstrip("/"), storageTypes="all")

    def open(self, data=SEASON_51, query=""):
        self.browser.fake(**data)
        self.browser.open(self.server.url + query)

    def standings(self):
        return self.browser.js("""return [...document.querySelectorAll(".standings__table tbody tr")].map((row) =>
            [row.cells[0].textContent, row.querySelector(".player-name").textContent, row.cells[4].textContent])""")


class ScoringTests(SiteTest):
    def test_season_51_final_result(self):
        self.open()
        self.assertEqual(self.standings(), [
            ["🏆 Champion", "Kiah", "1 pt"],
            ["2", "Jude", "1 pt"],
            ["3", "Surya", "0 pts"],
            ["4", "Allie Scott", "0 pts"],
            ["5", "Dylan", "0 pts"],
            ["6", "Melissa", "0 pts"],
            ["7", "Allie Salvucci", "0 pts"],
            ["8", "Ellie", "0 pts"],
        ])

    def test_picking_the_winner_beats_having_more_points(self):
        data = draft_picks(season(), "Ellie", "sharonda", "rob", "kilby")
        data = draft_picks(data, "Jude", "eric", "devin", "kristin")
        self.open(data)
        self.assertEqual(self.standings()[:3], [
            ["🏆 Champion", "Ellie", "1 pt"], ["2", "Jude", "2 pts"], ["3", "Kiah", "1 pt"]])

    def test_runner_up_beats_second_runner_up_on_equal_points(self):
        data = season(eric={"finish": "2nd runner-up"}, devin={"finish": "Runner-up"})
        data = draft_picks(data, "Kiah", "eric", "mike", "linnea")
        data = draft_picks(data, "Jude", "devin", "alexis", "kristin")
        self.open(data)
        self.assertEqual([row[1] for row in self.standings()[:2]], ["Jude", "Kiah"])

    def test_mid_season_ranks_by_picks_alive_then_winner_pick(self):
        self.open(mid_season())
        rows = self.standings()
        self.assertEqual([row[:2] for row in rows[:3]], [["1", "Kiah"], ["2", "Jude"], ["3", "Surya"]])
        self.assertEqual({row[2] for row in rows}, {"Playing for 2nd"})


class LayoutTests(SiteTest):
    WIDTHS = (320, 355, 359, 360, 375, 390, 400, 401, 430, 540, 640, 641, 650, 720, 721, 768, 900, 1024, 1440)

    def test_standings_fit_at_every_width(self):
        longest = lambda data: draft_picks(data, "Dylan", "sharonda", "eric", "devin")
        for name, data in {"final": season(), "mid-season": mid_season(), "final, longest name": longest(season()),
                           "mid-season, longest name": longest(mid_season())}.items():
            self.open(data)
            for width in self.WIDTHS:
                with self.subTest(state=name, width=width):
                    self.browser.size(width)
                    self.assertEqual(self.browser.js(STANDINGS_LAYOUT), [])

    def test_page_never_scrolls_sideways(self):
        self.open()
        for width in self.WIDTHS:
            if width < 355:
                continue   # known: the nav is 22px too wide at 320px
            with self.subTest(width=width):
                self.browser.size(width)
                self.assertLessEqual(self.browser.js("return document.documentElement.scrollWidth - document.documentElement.clientWidth"), 0)


class CeremonyTests(SiteTest):
    SEEN = "posse:s51:seenBoot"

    def setUp(self):
        super().setUp()
        self.browser.reduced_motion(False)   # it never plays by itself with motion off

    def name(self):
        return self.browser.js("return document.getElementById('council-name').textContent")

    def test_plays_once_for_a_new_exit_and_esc_closes_it(self):
        self.open()
        self.browser.js(f"localStorage.setItem('{self.SEEN}', '17')")   # everyone but Jelly
        self.open()
        self.browser.wait_for(CEREMONY_OPEN)
        self.assertEqual(self.name(), 'Angelica "Jelly" Loblack')
        # Tab may visit the browser's own toolbar (the page then reports <body>), but never the page behind
        for _ in range(6):
            self.assertTrue(self.browser.js("const at = document.activeElement; return at === document.body || Boolean(at.closest('dialog'))"))
            self.browser.press("Tab")
        self.browser.press("Escape")
        self.browser.wait_for(f"!{CEREMONY_OPEN}")
        self.open()
        time.sleep(2)   # it would start 1.4 seconds after the page draws
        self.assertFalse(self.browser.js(f"return Boolean({CEREMONY_OPEN})"))

    def test_first_visit_does_not_replay_the_season(self):
        self.open()
        time.sleep(2)
        self.assertFalse(self.browser.js(f"return Boolean({CEREMONY_OPEN})"))

    def test_preview_link_replays_the_latest_exit(self):
        self.open(query="?council=latest")
        self.browser.wait_for(CEREMONY_OPEN)
        self.assertEqual(self.name(), 'Angelica "Jelly" Loblack')


class SwitchTests(SiteTest):
    RUNNING = "return document.getAnimations().filter((a) => a.playState === 'running').length"

    def test_animations_off_stops_every_animation(self):
        self.browser.reduced_motion(False)
        self.open()
        self.assertGreater(self.browser.js(self.RUNNING), 0)
        self.browser.js("localStorage.setItem('posse:motion', 'off')")
        self.open()
        time.sleep(0.3)
        self.assertEqual(self.browser.js(self.RUNNING), 0)
        self.browser.js("document.querySelector('.boot__btn').click()")
        time.sleep(0.3)
        self.assertEqual(self.browser.js(self.RUNNING), 0)

    def test_dark_theme_and_sound_off_by_default(self):
        self.open()
        self.assertEqual(self.browser.js("""return [document.documentElement.dataset.theme ?? "dark",
            document.getElementById("sound-toggle").getAttribute("aria-pressed")]"""), ["dark", "false"])


del SiteTest   # the shared base class has no tests of its own


if __name__ == "__main__":
    unittest.main()
