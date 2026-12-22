"""Check that each archived draft can stand on its own when the live season changes.

Usage: python scripts/check_seasons.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def read_records(path, key, problems, season=None):
    try:
        data = json.loads((ROOT / path).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        # The live draft currently has no season field. Check it if one is added.
        if season is not None and (key == "castaways" or "season" in data):
            if data.get("season") != season:
                problems.append(f"{path}: expected season {season}, found {data.get('season')!r}")
        records = data.get(key)
        if not isinstance(records, list) or not all(isinstance(r, dict) for r in records):
            raise ValueError(f"expected a list of {key}")
        if not records:
            problems.append(f"{path}: the list of {key} is empty")
        return records
    except (OSError, ValueError) as exc:
        problems.append(f"{path}: {exc}")
        return []


def check_photo(season, person, field, problems):
    prefix = f"images/seasons/{season}/"
    value = person.get(field)
    label = f"Season {season}, {person.get('name', '?')} {field}"
    # Check both the site URL and the file it resolves to, including symlinks.
    if (not isinstance(value, str) or not value.startswith(prefix)
            or ".." in value.split("/") or any(ch in value for ch in "\\%?#:\0")
            or not (ROOT / value).resolve().is_relative_to(ROOT / prefix)):
        problems.append(f"{label}: expected a path inside {prefix}, got {value!r}")
    # Windows ignores upper and lower case in names but the live site doesn't, so compare the exact name
    elif value not in {p.relative_to(ROOT).as_posix() for p in (ROOT / prefix).rglob("*") if p.is_file()}:
        problems.append(f"{label}: missing {value}")


def check_season(entry, problems):
    season = entry.get("season")
    path = entry.get("path")
    if type(season) is not int or path != f"data/seasons/{season}/":
        problems.append(f"Invalid registry entry for season {season!r} with path {path!r}")
        return
    cast = read_records(path + "castaways.json", "castaways", problems, season)
    players = read_records(path + "draft.json", "players", problems, season)
    winners = [c for c in cast if c.get("status") == "winner"]
    if len(winners) != 1:
        problems.append(f"Season {season}: expected one winner, found {len(winners)}")

    ids = [c["id"] for c in cast if c.get("id")]
    for castaway in cast:
        check_photo(season, castaway, "photo", problems)
    for player in players:
        if "easterEgg" in player:
            check_photo(season, player, "easterEgg", problems)
        label = f"Season {season}, {player.get('name', '?')}"
        winner, picks = player.get("winner"), player.get("finalThree")
        if winner not in ids:
            problems.append(f"{label}: unknown winner pick {winner!r}")
        if not isinstance(picks, list):
            problems.append(f"{label}: missing or invalid finalThree")
            continue
        for pick in picks:
            if pick not in ids:
                problems.append(f"{label}: unknown finalThree pick {pick!r}")
        if winner not in picks:
            problems.append(f"{label}: winner pick {winner!r} is missing from finalThree")
    return f"Season {season}: {len(cast)} castaways, {len(players)} players"


def main():
    problems = []
    seasons = read_records("data/seasons.json", "seasons", problems)
    summaries = [check_season(entry, problems) for entry in seasons]
    if problems:
        sys.exit("\n".join(problems))
    print("OK")
    for summary in summaries:
        print(summary)


if __name__ == "__main__":
    main()
