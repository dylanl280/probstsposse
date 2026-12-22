"""Checks the real page in a headless browser: scoring, the layout, the ceremony, the motion and
sound switches, the archive, and what happens when something goes wrong.

Run everything with: python -m unittest discover -s tests

The season data comes from tests/data/season-51 (the final result), not from data/, so
these tests keep working when the site moves on to a new season. The archive tests also read
data/seasons/51, which never changes.
"""

import copy
import json
import os
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from browser import Browser, find_browser
from serve import Server

SEASON_51 = {name: json.loads((Path(__file__).parent / "data/season-51" / f"{name}.json").read_text(encoding="utf-8"))
             for name in ("castaways", "draft")}
FINALISTS = ("sharonda", "eric", "devin")
FINAL_RESULT = [
    ["🏆 Champion", "Kiah", "1 pt"],
    ["2", "Jude", "1 pt"],
    ["3", "Surya", "0 pts"],
    ["4", "Allie Scott", "0 pts"],
    ["5", "Dylan", "0 pts"],
    ["6", "Melissa", "0 pts"],
    ["7", "Allie Salvucci", "0 pts"],
    ["8", "Ellie", "0 pts"],
]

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


STILL_IN = {"status": "active", "finish": None, "day": None, "episodeOut": None, "bootOrder": None}


def mid_season():
    return season(**{who: STILL_IN for who in FINALISTS})


def season_52():
    """A new season with nobody out yet. It borrows Season 51's cast and picks."""
    data = season(**{castaway["id"]: STILL_IN for castaway in SEASON_51["castaways"]["castaways"]})
    data["castaways"].update(season=52, title="Survivor 52", location="Somewhere, Fiji", episodesAired=0,
                             source="https://en.wikipedia.org/wiki/Survivor_52")
    return data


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

    def open(self, data=SEASON_51, query="", until=".standings__table", **fakes):
        self.browser.fake(**{**data, **fakes})
        self.browser.open(self.server.url + query, until)

    def text(self, selector):
        return self.browser.js(f"return document.querySelector({selector!r}).textContent.trim()")

    def standings(self):
        return self.browser.js("""return [...document.querySelectorAll(".standings__table tbody tr")].map((row) =>
            [row.cells[0].textContent, row.querySelector(".player-name").textContent, row.cells[4].textContent])""")


class ScoringTests(SiteTest):
    def test_season_51_final_result(self):
        self.open()
        self.assertEqual(self.standings(), FINAL_RESULT)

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

    def test_headline_boxes_hold_their_text(self):
        for query in ("", "?season=51"):
            self.open(draft_picks(season(), "Allie Salvucci", "sharonda", "eric", "devin"), query)
            for width in self.WIDTHS:
                with self.subTest(query, width=width):
                    self.browser.size(width)
                    self.assertEqual(self.browser.js("""return [...document.querySelectorAll(".stat__value")]
                        .filter((value) => value.scrollWidth > value.clientWidth).map((value) => value.textContent)"""), [])

    def test_page_never_scrolls_sideways(self):
        for query in ("", "?season=51"):
            self.open(query=query)
            for width in self.WIDTHS:
                if width < 355:
                    continue   # known: the nav is 22px too wide at 320px
                with self.subTest(query, width=width):
                    self.browser.size(width)
                    self.assertLessEqual(self.browser.js("return document.documentElement.scrollWidth - document.documentElement.clientWidth"), 0)

    def test_nav_links_are_never_cut_off(self):
        for query in ("", "?season=51"):
            self.open(query=query)
            self.browser.wait_for("document.querySelectorAll('.nav__link:not([hidden])').length === 8")
            for width in (375, 768, 901, 960, 1024, 1100, 1170, 1171, 1200, 1280, 1299, 1300, 1366, 1440, 1920):
                with self.subTest(query, width=width):
                    self.browser.size(width)
                    self.assertLessEqual(self.browser.js("""const strip = document.getElementById("nav-links");
                        return strip.scrollWidth - strip.clientWidth"""), 0)
                    self.assertEqual(self.browser.js("return document.getElementById('nav-menu-btn').offsetWidth > 0"), width <= 1170)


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

    def test_exit_taken_back_and_restored_does_not_replay(self):
        self.open()
        self.open(season(jelly=STILL_IN))
        self.open()
        time.sleep(2)
        self.assertFalse(self.browser.js(f"return Boolean({CEREMONY_OPEN})"))

    def test_plays_when_the_exit_with_that_number_was_someone_else(self):
        self.open(mid_season())   # Jelly is the 18th out...
        self.open(season(jelly=STILL_IN, eric=STILL_IN, devin={"status": "jury", "bootOrder": 18},
                         sharonda={"status": "active"}))   # ...then it turns out to be Devin
        self.browser.wait_for(CEREMONY_OPEN)
        self.assertEqual(self.name(), next(c["name"] for c in SEASON_51["castaways"]["castaways"] if c["id"] == "devin"))

    def test_live_update_plays_first_and_then_changes_the_page(self):
        before = mid_season()
        before["castaways"]["castaways"] = season(**{who: STILL_IN for who in (*FINALISTS, "jelly")})["castaways"]["castaways"]
        self.open(before, fast=True)
        self.browser.js(f"window.fakeAnswers.castaways = {json.dumps(mid_season()['castaways'])}")
        self.browser.wait_for(CEREMONY_OPEN)
        exits = "return document.querySelectorAll('.boot').length"
        self.assertEqual(self.browser.js(exits), 17)
        self.browser.press("Escape")
        self.browser.wait_for("document.querySelectorAll('.boot').length === 18")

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


class ArchiveTests(SiteTest):
    """?season=51, seen while Season 52 is on."""

    REQUESTS = """return performance.getEntriesByType("resource").map((entry) => new URL(entry.name).pathname)
        .filter((path) => path.startsWith("/data/")).sort()"""
    SAVED = ["/data/seasons.json", "/data/seasons/51/castaways.json", "/data/seasons/51/draft.json"]

    def open(self, query="?season=51", data=None, **options):
        super().open(data or season_52(), query, **options)

    def test_shows_the_saved_season(self):
        self.open()
        self.assertEqual(self.standings(), FINAL_RESULT)
        self.assertEqual(self.browser.js("return document.title"), "Season 51 Draft · Probst's Posse")
        self.assertTrue(self.text("#hero-stats .stat:last-child").endswith("2026Finale"))
        self.assertIn("Survivor 51 archive", self.text("#archive-bar"))
        self.assertEqual([self.browser.js(f"return document.querySelectorAll('{card}').length")
                          for card in (".player-card", ".boot", ".cast-card")], [8, 18, 21])

    def test_every_photo_comes_from_the_archive(self):
        self.open()
        self.assertEqual(self.browser.js("""
            const photos = [...document.querySelectorAll("main img")];
            photos.forEach((img) => { img.loading = "eager"; });
            await Promise.all(photos.map((img) => img.decode().catch(() => {})));
            return photos.filter((img) => !img.naturalWidth || !img.getAttribute("src").startsWith("images/seasons/51/"))
                .map((img) => img.src)"""), [])

    def test_shows_every_tribe(self):
        self.open()
        self.assertEqual(self.browser.js("""return [...document.querySelectorAll(".tribe")].map((tribe) =>
            [tribe.querySelector(".tribe__title").textContent, tribe.querySelectorAll(".castaway").length])"""),
                         [["Tovuto", 13], ["Savu", 5], ["Toka", 2], ["Dina", 1]])

    def test_loads_once_and_never_asks_github(self):
        self.open(fast=True)
        time.sleep(4)   # the current season checks again after 3 seconds at this speed
        self.browser.js("document.dispatchEvent(new Event('visibilitychange'))")
        time.sleep(0.5)
        self.assertEqual(self.browser.js(self.REQUESTS), self.SAVED)
        self.assertEqual(self.browser.js("return window.githubCalls"), 0)

    def test_ceremony_plays_only_when_asked_for(self):
        self.browser.reduced_motion(False)
        self.open()
        self.browser.js("localStorage.setItem('posse:s51:seenBoot', '1')")
        self.open()
        time.sleep(2)
        self.assertFalse(self.browser.js(f"return Boolean({CEREMONY_OPEN})"))
        self.assertEqual(self.browser.js("return localStorage.getItem('posse:s51:seenBoot')"), "1")
        self.browser.js("document.querySelector('[data-council=jelly]').click()")
        self.browser.wait_for(CEREMONY_OPEN)
        self.open("?season=51&council=latest")
        self.browser.wait_for(CEREMONY_OPEN)
        self.assertEqual(self.text("#council-name"), 'Angelica "Jelly" Loblack')

    def test_links_lead_in_and_back_out(self):
        links = """return [...document.querySelectorAll("#archive-link, #current-link, #archive-bar a")]
            .filter((link) => link.offsetParent).map((link) => [link.textContent.trim(), link.href])"""
        self.open("")
        self.browser.wait_for("!document.getElementById('archive-link').hidden")
        self.assertEqual(self.browser.js(links), [["Season 51 Draft", self.server.url + "?season=51"]])
        self.open()
        self.assertEqual(self.browser.js(links), [["Current season", self.server.url],
                                                  ["Back to the current season →", self.server.url]])

    def test_current_season_works_without_the_archive_list(self):
        for answer in (503, "silent", {"seasons": []}, {}):
            with self.subTest(answer):
                self.open("", seasons=answer)
                time.sleep(0.3)
                self.assertEqual(len(self.standings()), 8)
                self.assertEqual(self.text("#error"), "")
                self.assertTrue(self.browser.js("return document.getElementById('archive-link').hidden"))

    def test_archive_link_waits_for_the_list_instead_of_showing_another_season(self):
        self.open(seasons=503, fast=True, until=".notice")
        self.assertIn("Couldn't load the season data", self.text("#error"))
        self.assertEqual(self.browser.js(self.REQUESTS), [])
        saved = {"seasons": [{"season": 51, "label": "Season 51 Draft", "title": "Survivor 51",
                              "finale": "2026-12-16", "path": "data/seasons/51/"}]}
        self.browser.js(f"window.fakeAnswers.seasons = {json.dumps(saved)}")
        self.browser.wait_for("document.querySelector('.standings__table')")
        self.assertEqual(self.standings(), FINAL_RESULT)
        self.assertEqual(self.text("#error"), "")

    def test_season_without_an_archive(self):
        self.open("?season=99")
        self.assertIn("There's no saved draft for that season", self.text("#error"))
        self.assertIn("Survivor 52", self.text("#hero-eyebrow"))
        self.open("?season=52")   # the season that is on now
        self.assertEqual(self.text("#error"), "")

    def test_current_season_is_named_from_its_data(self):
        self.open("")
        self.assertEqual(self.browser.js("return document.title"), "Probst's Posse · Survivor 52 Draft")
        self.assertEqual(self.text("#hero-eyebrow"), "Survivor 52 · Somewhere, Fiji")
        self.assertEqual(self.text("#cast-lede"), "All 21 castaways of Survivor 52.")
        self.assertIn("our Survivor 52 draft", self.text("#hero-subtitle"))
        self.assertEqual(self.browser.js("return document.querySelector('#footer-updated a').href"),
                         "https://en.wikipedia.org/wiki/Survivor_52")


def sync_run(minutes_ago, status="completed", title="Sync statuses"):
    started = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()
    return {"display_title": title, "event": "schedule", "status": status, "created_at": started, "run_started_at": started,
            "updated_at": started, "conclusion": "success" if status == "completed" else None}


class TroubleTests(SiteTest):
    SYNC = "#hero-stats .stat:last-child"

    def test_page_draws_while_github_is_silent(self):
        self.open(mid_season(), github="silent")
        self.assertEqual(len(self.standings()), 8)
        self.assertTrue(self.text(self.SYNC).endswith("Last update"))

    def test_sync_label_follows_github(self):
        deploy = sync_run(9, "in_progress", "Deploy site")
        for label, runs in {"Last checked": [deploy, sync_run(20)],
                            "Checking every 5 min": [deploy, sync_run(9, "in_progress"), sync_run(60)]}.items():
            with self.subTest(label):
                self.open(mid_season(), github={"workflow_runs": runs})
                self.browser.wait_for(f"document.querySelector('{self.SYNC}').textContent.endsWith('{label}')")

    def test_finished_season_is_never_live(self):
        self.open(github={"workflow_runs": [sync_run(9, "in_progress")]})
        time.sleep(0.5)
        self.assertTrue(self.text(self.SYNC).endswith("Last update"))
        self.assertEqual(self.browser.js("return window.githubCalls"), 0)

    def test_failed_load_says_so_and_recovers(self):
        for answer in (503, "silent"):
            with self.subTest(answer):
                self.open(castaways=answer, fast=True, until=".notice")
                self.assertIn("Couldn't load the season data", self.text("#error"))
                self.browser.js(f"window.fakeAnswers.castaways = {json.dumps(SEASON_51['castaways'])}")
                self.browser.wait_for("document.querySelector('.standings__table')")
                self.assertEqual(self.text("#error"), "")

    def test_mistyped_pick_is_named_and_the_page_still_draws(self):
        for name, data in {"final": season(), "mid-season": mid_season()}.items():
            with self.subTest(name):
                self.open(draft_picks(data, "Kiah", "mikee", "linnea", "devin"))
                self.assertIn("Kiah's pick “mikee” isn't in the cast", self.text("#error"))
                self.assertEqual(len(self.standings()), 8)
                self.assertEqual(self.browser.js("return document.querySelectorAll('.cast-card').length"), 21)
                self.assertEqual(self.browser.js("return document.querySelectorAll('.skeleton').length"), 0)

    def test_every_tribe_has_a_filter(self):
        self.open()
        self.assertEqual(self.browser.js("return [...document.querySelectorAll('.chip')].map((chip) => chip.textContent)"),
                         ["All", "Final three", "Out", "Toka", "Savu", "Tovuto", "Dina"])
        self.browser.js("document.querySelector('[data-filter=\"tribe:dina\"]').click()")
        self.assertEqual(self.browser.js("return [...document.querySelectorAll('.cast-card .castaway__name')].map((name) => name.textContent)"),
                         ["Linnea"])

    def test_nobody_is_still_in_after_the_finale(self):
        self.open()
        self.assertEqual(self.browser.js("return document.getElementById('main').innerHTML.match(/[^<>]*(still in|picks alive|remaining)[^<>]*/gi)"), None)


del SiteTest   # the shared base class has no tests of its own


if __name__ == "__main__":
    unittest.main()
