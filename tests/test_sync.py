"""Checks when scripts/sync.sh asks Wikipedia: every run while a season is on, and no scheduled run
in the off-season.

It runs the real script in a throwaway repository. The scraper, the clock, GitHub and the live
site are stand-ins, so nothing leaves this computer.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Each stand-in writes what it was asked to do to calls.txt
STAND_INS = {
    # `gh run list` finds $WATCHERS other watchers, or "false" when asked about recent deploys
    "gh": """echo "gh $*" >> "$CALLS"
case "$*" in *displayTitle*) echo false;; *"run list"*) echo "${WATCHERS:-0}";; esac""",
    "curl": 'cat "$LIVE_DATA"',
    # The clock says it's $NOW
    "date": """real=/usr/bin/date; [ -x "$real" ] || real=/bin/date
case "$*" in
  *"-d tomorrow "*) exec "$real" -u -d "$("$real" -u -d "$NOW + 1 day" +%F) 06:00" +%s;;
  *"-d today "*) exec "$real" -u -d "$("$real" -u -d "$NOW" +%F) 06:00" +%s;;
  *"-d @"*) exec "$real" "$@";;
  *) exec "$real" -u -d "$NOW" "${@: -1}";;
esac""",
}
SCRAPER = """import os
with open(os.environ["CALLS"], "a") as calls:
    calls.write("wikipedia\\n")
"""

PREMIERE = "2027-02-24"   # a Wednesday
WEDNESDAY, FRIDAY = "2027-03-03 12:00", "2027-03-05 12:00"


def find_bash():
    if os.name != "nt":
        return shutil.which("bash")
    # Plain "bash" on Windows may be the Linux subsystem, so use the one that comes with Git
    git = shutil.which("git")
    return next((str(path) for folder in Path(git).resolve().parents for path in [folder / "bin/bash.exe"]
                 if path.is_file()), None) if git else None


@unittest.skipUnless(find_bash() or os.environ.get("CI"), "needs bash")
class SyncTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        self.repo = self.folder / "repo"
        (self.repo / "scripts").mkdir(parents=True)
        (self.repo / "data").mkdir()
        shutil.copy(ROOT / "scripts/sync.sh", self.repo / "scripts")
        (self.repo / "scripts/update_status.py").write_text(SCRAPER)
        (self.folder / "stand-ins").mkdir()
        for name, body in STAND_INS.items():
            path = self.folder / "stand-ins" / name
            path.write_text(f"#!/usr/bin/env bash\n{body}\n", newline="\n")
            path.chmod(0o755)

    def git(self, *args, cwd=None):
        subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.com", *args],
                       cwd=cwd or self.repo, check=True, capture_output=True)

    def run_sync(self, winner=False, archived=(51,), event="schedule", now=FRIDAY,
                 watchers=0, live=None, data=None):
        """Runs the script once and returns what it did: "wikipedia" for each check, and each gh command."""
        cast = data or json.dumps({"season": 52, "premiere": PREMIERE,
                                   "castaways": [{"status": "winner" if winner else "active"}, {"status": "active"}]})
        (self.repo / "data/castaways.json").write_text(cast, newline="\n")
        (self.repo / "data/seasons.json").write_text(json.dumps({"seasons": [{"season": n} for n in archived]}), newline="\n")
        (self.folder / "live.json").write_text(live or cast, newline="\n")
        calls = self.folder / "calls.txt"
        calls.write_text("")
        shutil.rmtree(self.repo / ".git", ignore_errors=True)
        origin = Path(tempfile.mkdtemp(dir=self.folder))
        self.git("init", "--quiet", "--bare", "--initial-branch=main", ".", cwd=origin)
        self.git("init", "--quiet", "--initial-branch=main")
        self.git("add", ".")
        self.git("commit", "--quiet", "-m", "start")
        self.git("remote", "add", "origin", origin.as_posix())
        self.git("push", "--quiet", "origin", "main")
        # MAX_RUNTIME=0 makes a watcher hand over straight after its first check
        result = subprocess.run(
            [find_bash(), "-c", 'PATH="$PWD/../stand-ins:$PATH" exec bash scripts/sync.sh'], cwd=self.repo,
            capture_output=True, text=True, timeout=60,
            env={**os.environ, "GITHUB_EVENT_NAME": event, "GITHUB_RUN_ID": "1", "MODE": "auto", "MAX_RUNTIME": "0",
                 "PYTHON": sys.executable, "CALLS": calls.as_posix(), "LIVE_DATA": (self.folder / "live.json").as_posix(),
                 "NOW": now, "WATCHERS": str(watchers)})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.output = result.stdout
        return [line for line in calls.read_text().splitlines() if not line.startswith("gh run list")]

    def test_checks_once_on_an_ordinary_day_in_season(self):
        self.assertEqual(self.run_sync(), ["wikipedia"])

    def test_watches_on_wednesday_in_season(self):
        calls = self.run_sync(now=WEDNESDAY)
        self.assertEqual(calls[0], "wikipedia")
        self.assertIn("mode=watch", calls[1])

    def test_starts_on_the_day_of_the_premiere(self):
        for before in ("2027-02-17 12:00", "2027-02-23 23:53"):   # the Wednesday before, and the last minutes
            self.assertEqual(self.run_sync(now=before), [])
            self.assertIn("the season is upcoming", self.output)
        calls = self.run_sync(now=f"{PREMIERE} 00:08")
        self.assertEqual(calls[0], "wikipedia")
        self.assertIn("mode=watch", calls[1])

    def test_rests_once_the_season_is_archived(self):
        self.assertEqual(self.run_sync(winner=True, archived=(51, 52), now=WEDNESDAY), [])
        self.assertIn("the season is archived", self.output)

    def test_keeps_checking_but_not_watching_between_the_winner_and_the_archive(self):
        self.assertEqual(self.run_sync(winner=True, now=WEDNESDAY), ["wikipedia"])
        self.assertEqual(self.run_sync(winner=True, now=WEDNESDAY, watchers=1), [])   # the finale's watcher is still on

    def test_a_run_started_by_hand_always_checks(self):
        self.assertEqual(self.run_sync(archived=(51, 52), event="workflow_dispatch"), ["wikipedia"])

    def test_off_season_still_repairs_a_deploy_that_got_stuck(self):
        calls = self.run_sync(archived=(51, 52), live="{}")
        self.assertEqual(calls, ["gh workflow run site.yml --ref main -f mode=deploy"])

    def test_checks_when_the_data_cannot_be_read(self):
        self.assertEqual(self.run_sync(data="{}"), ["wikipedia"])


if __name__ == "__main__":
    unittest.main()
