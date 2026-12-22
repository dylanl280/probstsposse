import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts import update_status as scraper


FIXTURES = Path(__file__).parent / "fixtures"
WIKI = "https://en.wikipedia.org"
TRIBES = {"toka": {"name": "Toka", "color": "yellow", "meaning": None}}


def fixture(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def castaway(first, last, **fields):
    return {
        "shortName": first, "wikiLastName": last, "originalTribe": "toka", "tribe": "toka",
        "status": "active", "finish": None, "day": None, "episodeOut": None, "bootOrder": None,
        **fields,
    }


def wiki_table(records):
    rows = "\n".join(f"|-\n! {{{{sortname|{first}|{last}}}}}\n| {{{{stribe|toka}}}} || {finish} || {day}"
                     for first, last, finish, day in records)
    return f"""== Contestants ==
{{| class="wikitable"
! Contestant !! Tribe !! Placement !! Day
{rows}
|}}
"""


class ContestantParsingTests(unittest.TestCase):
    def test_finale_tribes_for_all_21_castaways(self):
        rows = scraper.parse_contestants(fixture("survivor-51-final.wiki"))
        self.assertEqual([(r["last"], r["originalTribe"], r["tribe"]) for r in rows], [
            ("Puglia", "toka", "toka"),
            ("Sani", "savu", "savu"),
            ("Antonson", "savu", "savu"),
            ("Cannaday", "toka", "toka"),
            ("Doore", "toka", "savu"),
            ("Levine", "savu", "savu"),
            ("Capobianco", "savu", "dina"),
            ("Jean-Charles", "savu", "savu"),
            ("Booker", "toka", "tovuto"),
            ("Flickinger", "savu", "tovuto"),
            ("Kilby", "toka", "tovuto"),
            ("Kelly", "toka", "tovuto"),
            ("Nestor", "toka", "tovuto"),
            ("Krull", "savu", "tovuto"),
            ("Chavez", "savu", "tovuto"),
            ("Nguyen", "toka", "tovuto"),
            ("Pinsky", "toka", "tovuto"),
            ("Loblack", "toka", "tovuto"),
            ("Macksoud", "savu", "tovuto"),
            ("Way", "toka", "tovuto"),
            ("Cox", "savu", "tovuto"),
        ])

    def test_finale_shared_placement_and_day_and_brady(self):
        rows = {r["last"]: r for r in scraper.parse_contestants(fixture("survivor-51-final.wiki"))}
        self.assertEqual((rows["Capobianco"]["finish"], rows["Capobianco"]["day"]), ("6th voted out", 10))
        self.assertEqual((rows["Kilby"]["finish"], rows["Kilby"]["day"]),
                         ("9th & 10th voted out 1st & 2nd jury members", 15))
        self.assertEqual((rows["Way"]["finish"], rows["Way"]["day"]), ("Co-runners-up", 26))
        self.assertEqual((rows["Cox"]["finish"], rows["Cox"]["day"]), ("Sole Survivor", 26))
        brady = rows["Booker"]["finish"]
        self.assertEqual(brady, "8th voted out Withdrew from jury")
        self.assertEqual(scraper.status_from_finish(brady), "voted_out")

    def test_headers_locate_columns_and_spans_keep_their_positions(self):
        text = """== Contestants ==
{| class="wikitable"
! rowspan=2 | Contestant !! colspan=3 | Tribe !! rowspan=2 | Note !! colspan=2 | Finish
|-
! Original !! Switched !! Merged !! Day !! Placement
|-
! {{sortname|A|One}}
| rowspan='2' {{stribe|yellow}} || {{stribe|purple}} || rowspan=2 {{stribe|blue}}
| 2nd jury member || rowspan=2| Day 15 || rowspan=2| Ejected
|-
! {{sortname|B|Two}}
| {{stribe|green}} || Day 99
|-
! {{sortname|C|Three}}
| {{stribe|red}} || colspan=2 | {{stribe|none}}
| Jury member || Day 18 || Removed due to an injury
|}
"""
        rows = scraper.parse_contestants(text)
        self.assertEqual([(r["originalTribe"], r["tribe"], r["day"], r["finish"]) for r in rows], [
            ("yellow", "blue", 15, "Ejected"),
            ("yellow", "blue", 15, "Ejected"),
            ("red", "red", 18, "Removed due to an injury"),
        ])
        self.assertEqual(scraper.status_from_finish(rows[2]["finish"]), "voted_out")

    def test_struck_through_jury_text_is_removed(self):
        struck = (
            "<s>1st jury member</s>", '<DEL class="old">1st jury member</DEL>',
            "<strike>1st jury member</strike>", "{{s|1st jury member}}",
            "{{s|{{nowrap|1st jury member}}}}",
        )
        for markup in struck:
            with self.subTest(markup=markup):
                row, = scraper.parse_contestants(wiki_table([("A", "One", f"8th voted out {markup}", "Day 14")]))
                self.assertEqual(row["finish"], "8th voted out")
                self.assertEqual(scraper.status_from_finish(row["finish"]), "voted_out")

    def test_placement_placeholders_and_other_results(self):
        for placement in ("", "TBD", "tba", "-", "–", "&mdash;", "— —", "{{TBA}}", "<small>&nbsp;</small>"):
            with self.subTest(placement=placement):
                row, = scraper.parse_contestants(wiki_table([("A", "One", placement, "")]))
                self.assertIsNone(row["finish"])
                self.assertEqual(scraper.status_from_finish(row["finish"]), "active")
        for finish in ("Ejected", "Disqualified", "Removed"):
            with self.subTest(finish=finish):
                row, = scraper.parse_contestants(wiki_table([("A", "One", finish, "Day 9")]))
                self.assertEqual(row["finish"], finish)
                self.assertEqual(scraper.status_from_finish(row["finish"]), "voted_out")


class ScraperTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.data_file = Path(folder) / "data" / "castaways.json"
        self.data_file.parent.mkdir()
        self.archive_file = self.data_file.parent / "seasons" / "51" / "castaways.json"
        self.archive_file.parent.mkdir(parents=True)
        self.archived_bytes = b'{"status":"frozen"}\n'
        self.archive_file.write_bytes(self.archived_bytes)
        self.enterContext(patch.object(scraper, "DATA_FILE", self.data_file))
        self.fetch = self.enterContext(patch.object(scraper, "fetch_wikitext"))
        self.output = self.enterContext(redirect_stdout(io.StringIO()))

    def tearDown(self):
        self.assertEqual(self.archive_file.read_bytes(), self.archived_bytes)

    def seed(self, castaways, **fields):
        data = {"season": 52, "episodesAired": 0, "tribes": TRIBES, "castaways": castaways, **fields}
        self.data_file.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
        return self.data_file.read_bytes()

    def sync(self, wiki, *args):
        self.output.seek(0)
        self.output.truncate()
        self.fetch.return_value = wiki
        with patch.object(sys, "argv", ["update_status.py", *args]):
            scraper.main()
        return self.output.getvalue()

    def read_castaways(self):
        return json.loads(self.data_file.read_text(encoding="utf-8"))["castaways"]

    def test_fetches_quoted_source_page_and_falls_back_to_season(self):
        wiki = wiki_table([("A", "One", "", "")])
        for source, page in (
            (f"{WIKI}/wiki/Survivor:_Palau_(U.S.%20season)?oldid=9#Contestants", "Survivor%3A_Palau_%28U.S.%20season%29"),
            (f"{WIKI}/wiki/Survivor: Cagayan", "Survivor%3A%20Cagayan"),
            (f"{WIKI}/", "Survivor_52"),
        ):
            with self.subTest(source=source):
                self.seed([castaway("A", "One")], source=source)
                self.assertEqual(self.sync(wiki), "No changes.\n")
                self.fetch.assert_called_with(f"{WIKI}/w/index.php?title={page}&action=raw")
        self.seed([castaway("A", "One")], season=53)
        self.sync(wiki)
        self.fetch.assert_called_with(f"{WIKI}/w/index.php?title=Survivor_53&action=raw")

    def test_preseason_fixture_without_table_is_a_noop(self):
        wiki = fixture("survivor-52-preseason.wiki")
        before = self.seed([castaway("A", "One")], source=f"{WIKI}/wiki/Survivor_52")
        self.assertIn("Skipping the pre-season sync.", self.sync(wiki))
        self.assertEqual(self.data_file.read_bytes(), before)
        self.fetch.assert_called_once_with(f"{WIKI}/w/index.php?title=Survivor_52&action=raw")

    def test_missing_table_fails_when_results_exist(self):
        before = self.seed([castaway("A", "One", status="voted_out")])
        for wiki in (fixture("survivor-52-preseason.wiki"), "== Contestants ==\nCasting is underway.\n== Episodes ==\n{| class=\"wikitable\"\n|}\n"):
            with self.subTest(heading_present=wiki.startswith("==")):
                with self.assertRaisesRegex(SystemExit, r"ERROR: Wikipedia has no Contestants table"):
                    self.sync(wiki)
                self.assertEqual(self.data_file.read_bytes(), before)

    def test_threshold_rounds_up_for_18_castaways(self):
        names = [(f"First{i}", f"Last{i}") for i in range(18)]
        before = self.seed([castaway(*name) for name in names])
        records = [(*name, "", "") for name in names]
        with self.assertRaisesRegex(SystemExit, "only matched 15 contestant rows"):
            self.sync(wiki_table(records[:15]))
        self.assertEqual(self.data_file.read_bytes(), before)
        self.assertEqual(self.sync(wiki_table(records[:16])), "No changes.\n")

    def test_partial_november_edit_does_not_revive_carter(self):
        wiki = fixture("survivor-51-nov26-incomplete.wiki")
        rows = scraper.parse_contestants(wiki)
        missing = next(row for row in rows if row["last"] == "Krull")
        self.assertIsNone(missing["finish"])
        self.assertIsNone(missing["day"])
        roster = [castaway(row["first"], row["last"]) for row in rows]
        carter = next(c for c in roster if c["wikiLastName"] == "Krull")
        carter.update(status="jury", finish="12th voted out 5th jury member", day=19, episodeOut=10,
                      bootOrder=14, originalTribe="savu", tribe="tovuto")
        self.seed(roster, season=51)
        self.assertIn("::warning::Wikipedia would return Carter to active", self.sync(wiki))
        self.assertEqual(next(c for c in self.read_castaways() if c["wikiLastName"] == "Krull"), carter)

        self.assertIn("Carter.status: 'jury' -> 'active'", self.sync(wiki, "--allow-revive"))
        updated = next(c for c in self.read_castaways() if c["wikiLastName"] == "Krull")
        self.assertEqual(updated["status"], "active")
        for key in ("finish", "day", "episodeOut", "bootOrder"):
            self.assertIsNone(updated[key])

    def test_protected_exit_keeps_its_boot_number_even_if_the_row_moves(self):
        before = castaway("A", "One", status="voted_out", finish="Quit", bootOrder=1)
        self.seed([before, castaway("B", "Two")])
        wiki = wiki_table([("B", "Two", "1st voted out", "Day 9"), ("A", "One", "TBD", "")])
        self.sync(wiki)
        first, second = self.read_castaways()
        self.assertEqual(first, before)
        self.assertEqual(second["bootOrder"], 2)

    def test_dry_run_manual_override_and_lf_write(self):
        manual = castaway("A", "One", manualOverride=True)
        before = self.seed([manual, castaway("B", "Two", hometown="Montréal")])
        wiki = wiki_table([("A", "One", "Quit", "Day 2"), ("B", "Two", "Disqualified", "Day 4")])
        self.assertIn("B.status: 'active' -> 'voted_out'", self.sync(wiki, "--dry-run"))
        self.assertEqual(self.data_file.read_bytes(), before)
        self.sync(wiki)
        first, second = self.read_castaways()
        self.assertEqual(first, manual)
        self.assertEqual((second["finish"], second["bootOrder"], second["hometown"]), ("Disqualified", 2, "Montréal"))
        written = self.data_file.read_bytes()
        self.assertIn("Montréal".encode("utf-8"), written)
        self.assertNotIn(b"\r", written)
        self.assertTrue(written.endswith(b"\n"))
        self.assertEqual(self.sync(wiki, "--dry-run"), "No changes.\n")


if __name__ == "__main__":
    unittest.main()
