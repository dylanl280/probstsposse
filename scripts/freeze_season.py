"""Save the finished draft and its photos before the live files are reused.

Usage: python scripts/freeze_season.py 51 --finale 2026-12-16 [--dry-run] [--force]
"""

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
REGISTRY = DATA / "seasons.json"


def read_json(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path.name}: expected a JSON object")
    return data


def rewrite_photos(season, cast, draft):
    """Check every source before copying anything, even on a dry run."""
    photos = []

    def rewrite(person, field, folder):
        original = person.get(field)
        if (not isinstance(original, str) or original != f"images/{folder}/{Path(original).name}"
                or any(ch in original for ch in "\\%?#:\0")):
            raise ValueError(f"Invalid {field} for {person.get('name')}: {original!r}")
        source = ROOT / original
        if not source.is_file():
            raise ValueError(f"Missing photo: {original}")
        person[field] = f"images/seasons/{season}/{folder}/{source.name}"
        photos.append((source, ROOT / person[field]))

    for castaway in cast["castaways"]:
        rewrite(castaway, "photo", "castaways")
    for player in draft["players"]:
        if "easterEgg" in player:
            rewrite(player, "easterEgg", "easter")
    return photos


def save_archive(photos, files):
    # Verify all the copies before replacing any part of an existing archive.
    (DATA / "seasons").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DATA / "seasons") as temp:
        for source, target in photos.items():
            copy = Path(temp) / target.relative_to(ROOT)
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, copy)
            if hashlib.sha256(source.read_bytes()).digest() != hashlib.sha256(copy.read_bytes()).digest():
                raise ValueError(f"SHA-256 mismatch copying {source.name}")
        for target, data in files.items():
            copy = Path(temp) / target.relative_to(ROOT)
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        # Publish the registry last so it only lists complete seasons.
        for target in [*photos.values(), *files]:
            target.parent.mkdir(parents=True, exist_ok=True)
            (Path(temp) / target.relative_to(ROOT)).replace(target)


def freeze(season, finale, force, dry_run):
    cast = read_json(DATA / "castaways.json")
    draft = read_json(DATA / "draft.json")
    folder = DATA / "seasons" / str(season)
    for name, number in (("castaways", cast.get("season")), ("draft", draft.get("season", season))):
        if number != season:
            raise ValueError(f"data/{name}.json is for season {number}, expected {season}")
    if not force and not any(c.get("status") == "winner" for c in cast["castaways"]):
        raise ValueError(f"Season {season} has no winner yet. Use --force to freeze it anyway.")
    if not force and folder.exists():
        raise ValueError(f"Season {season} already exists. Use --force to replace it.")

    entry = {
        "season": season,
        "label": f"Season {season} Draft",
        "title": cast["title"],
        "location": cast["location"],
        "premiere": cast["premiere"],
        "finale": finale,
        "path": f"data/seasons/{season}/",
        "source": cast["source"],
    }
    registry = read_json(REGISTRY) if REGISTRY.exists() else {"seasons": []}
    seasons = [s for s in registry["seasons"] if s["season"] != season]
    registry["seasons"] = sorted([*seasons, entry], key=lambda s: s["season"])

    paths = rewrite_photos(season, cast, draft)
    photos = dict(paths)  # Two players can share a photo.
    frozen = {}
    for key, value in cast.items():
        frozen[key] = value
        if key == "source":
            frozen["finale"] = finale
            frozen["archivedAt"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

    files = {folder / "castaways.json": frozen, folder / "draft.json": draft, REGISTRY: registry}
    # A linked archive directory could send a forced overwrite into the live folders.
    for target in [*photos.values(), *files]:
        if target.parent.resolve() != target.parent:
            raise ValueError(f"Archive directory points elsewhere: {target.parent}")
    if dry_run:
        print(f"Dry run: would copy and verify {len(photos)} photos and rewrite {len(paths)} paths.")
    else:
        save_archive(photos, files)
        print(f"Copied and verified {len(photos)} photos (SHA-256). Rewrote {len(paths)} paths.")
    print(f"Files: {entry['path']}castaways.json, {entry['path']}draft.json")
    print(f"data/seasons.json: {json.dumps(entry, ensure_ascii=False)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("season", type=int)
    parser.add_argument("--finale", required=True, type=date.fromisoformat, metavar="YYYY-MM-DD")
    parser.add_argument("--force", action="store_true", help="Allow no winner or replace an existing archive")
    parser.add_argument("--dry-run", action="store_true", help="Preview the freeze without writing files")
    args = parser.parse_args()
    try:
        freeze(args.season, args.finale.isoformat(), args.force, args.dry_run)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        sys.exit(f"ERROR: {exc}")


if __name__ == "__main__":
    main()
