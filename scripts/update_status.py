"""Sync data/castaways.json from the season's Wikipedia page (from its source URL).

Reads the "Contestants" table (tribe + finish for each castaway) and the episode
list (to map elimination days to episodes). Bios and photos are never touched.
Castaways with "manualOverride": true are skipped so hand edits always win.
Up to two exits can be reversed after 30 minutes without a Wikipedia edit.
Use --allow-revive to bypass both limits for a verified correction.

Standard library only. Usage: python scripts/update_status.py [--dry-run] [--allow-revive]
"""

import html
import json
import math
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from pathlib import Path
from urllib.parse import quote, unquote, urlencode, urlsplit

USER_AGENT = "ProbstsPosseDraftTracker/1.0 (https://github.com/dylanl280/probstsposse)"
DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "castaways.json"
SYNCED_FIELDS = ("tribe", "originalTribe", "status", "finish", "day", "episodeOut", "bootOrder")
SORT_NAME = re.compile(r"\{\{\s*sortname\s*\|([^|}]*)\|([^|}]*)", re.I)
REDIRECT = re.compile(r"^[\s\ufeff]*#redirect\b\s*:?\s*", re.I)
REVISION_WAIT = timedelta(minutes=30)
MAX_REVIVALS = 2


def wiki_title(data):
    path = urlsplit(data.get("source") or "").path
    return unquote(path.rstrip("/").rsplit("/", 1)[-1]) or f"Survivor_{data['season']}"


def fetch_wikitext(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8")


def fetch_season(title):
    """Follow at most one raw wikitext redirect and keep the resolved page title."""
    for attempt in range(2):
        url = f"https://en.wikipedia.org/w/index.php?title={quote(title, safe='')}&action=raw"
        text = fetch_wikitext(url)
        redirect = REDIRECT.match(text)
        if not redirect:
            rows = parse_contestants(text)
            if attempt and not rows:
                raise ValueError(f"Wikipedia redirect target {title!r} has no Contestants table")
            return title, text, rows
        if attempt:
            raise ValueError(f"Wikipedia redirect target {title!r} is another redirect")
        link = re.match(r"\[\[([^\]#|\n]+)(?:[#|][^\]\n]*)?\]\]", text[redirect.end():])
        if not link or not link[1].strip():
            raise ValueError(f"invalid Wikipedia redirect on {title!r}")
        title = link[1].strip()


def latest_revision_time(title):
    """An unavailable or malformed timestamp cannot establish that the page has settled."""
    query = urlencode({
        "action": "query", "titles": title, "prop": "revisions", "rvprop": "timestamp",
        "rvlimit": 1, "format": "json", "formatversion": 2,
    })
    req = urllib.request.Request(f"https://en.wikipedia.org/w/api.php?{query}", headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            page = json.load(resp)["query"]["pages"][0]
        timestamp = datetime.fromisoformat(page["revisions"][0]["timestamp"])
        return timestamp if timestamp.tzinfo is not None else None
    except (OSError, HTTPException, KeyError, IndexError, TypeError, ValueError):
        return None


def split_outside_templates(text, sep):
    """Split on sep, ignoring occurrences inside {{...}} or [[...]]."""
    parts, depth, buf, i = [], 0, "", 0
    while i < len(text):
        two = text[i:i + 2]
        if two in ("{{", "[["):
            depth += 1
            buf += two
            i += 2
        elif two in ("}}", "]]"):
            depth = max(0, depth - 1)
            buf += two
            i += 2
        elif depth == 0 and text.startswith(sep, i):
            parts.append(buf)
            buf = ""
            i += len(sep)
        else:
            buf += text[i]
            i += 1
    parts.append(buf)
    return parts


def strip_cell_attributes(cell):
    """Separate attributes from content, including a tribe template after no pipe."""
    m = re.match(r"""\s*((?:[\w-]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s|{]+)\s*)+)(?:\||(?=\{\{|$))""", cell)
    if m:
        return m.group(1), cell[m.end():]
    return "", cell


def plain_text(wikitext):
    text = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", wikitext, flags=re.S)
    text = re.sub(r"\{\{efn[^{}]*\}\}", "", text)
    text = re.sub(r"\{\{nowrap\|([^{}]*)\}\}", r"\1", text)
    text = re.sub(r"<br\s*/?>", " ", text)
    text = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", text)
    text = re.sub(r"\{\{[^{}]*\}\}", "", text)
    text = re.sub(r"'{2,}", "", text)
    text = re.sub(r"</?[a-zA-Z][^>]*>", "", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def placement_text(cell):
    text = re.sub(r"<(s|del|strike)\b[^>]*>.*?</\1\s*>", "", cell, flags=re.I | re.S)
    # Balance template delimiters so {{s|{{nowrap|1st jury member}}}} is removed as a unit.
    while strike := re.search(r"\{\{\s*s\s*\|", text, re.I):
        depth = 1
        for token in re.finditer(r"\{\{|\}\}", text[strike.end():]):
            depth += 1 if token.group() == "{{" else -1
            if depth == 0:
                text = text[:strike.start()] + text[strike.end() + token.end():]
                break
        else:
            break
    finish = plain_text(text)
    if re.fullmatch(r"TBD|TBA|[-‐‑‒–—―−\s]*", finish, re.I):
        return None
    return finish


def tribes_in(cell):
    return [t.strip().lower() for t in re.findall(r"\{\{\s*stribe\s*\|([^|}]+)", cell, re.I)
            if t.strip().lower() not in ("none", "")]


def table_rows(table):
    """Yield rows keyed by physical column, filling both kinds of merged cells."""
    carried = {}  # column -> (remaining rows, cell text)
    for row in re.split(r"(?m)^[ \t]*\|-[^\n]*\n", table):
        cells = []
        for line in row.splitlines():
            line = line.lstrip()
            if line.startswith("!"):
                for group in split_outside_templates(line[1:], "!!"):
                    cells.extend(split_outside_templates(group, "||"))
            elif line.startswith("|") and not line.startswith("|+"):
                cells.extend(split_outside_templates(line[1:], "||"))
            elif cells and line:
                cells[-1] += "\n" + line

        columns = {col: content for col, (_, content) in carried.items()}
        carried = {col: (left - 1, content) for col, (left, content) in carried.items() if left > 1}
        col = 0
        for cell in cells:
            while col in columns:
                col += 1
            attrs, content = strip_cell_attributes(cell)
            rowspan = re.search(r"""(?:^|\s)rowspan\s*=\s*["']?(\d+)""", attrs, re.I)
            colspan = re.search(r"""(?:^|\s)colspan\s*=\s*["']?(\d+)""", attrs, re.I)
            width = max(1, int(colspan.group(1))) if colspan else 1
            height = max(1, int(rowspan.group(1))) if rowspan else 1
            for index in range(col, col + width):
                columns[index] = content
                if height > 1:
                    carried[index] = (height - 1, content)
            col += width
        if columns:
            yield columns


def contestant_columns(headers):
    labels = {}
    for row in headers:
        for col, cell in row.items():
            labels.setdefault(col, set()).add(plain_text(cell).casefold())
    placement = next((col for col, names in labels.items() if "placement" in names), None)
    day = next((col for col, names in labels.items() if "day" in names), None)
    tribe_columns = sorted(col for col, names in labels.items() if names & {"tribe", "tribes"})
    original = next((col for col, names in labels.items() if names & {"original", "original tribe"}), None)
    if original is None and len(tribe_columns) == 1:
        original = tribe_columns[0]
    if original is None or placement is None or day is None:
        raise ValueError("could not find the tribe, Placement and Day columns in Wikipedia's Contestants table")
    if not tribe_columns:
        # A single header row may list stages directly instead of grouping them under Tribe.
        tribe_columns = list(range(original, min(placement, day)))
    return original, tribe_columns, placement, day


def parse_contestants(wikitext):
    wikitext = re.sub(r"<!--.*?-->", "", wikitext, flags=re.S)
    section = re.search(r"^==[ \t]*Contestants[ \t]*==[ \t]*\r?$(.*?)(?=^==(?!=)|\Z)",
                        wikitext, re.I | re.M | re.S)
    if not section:
        return []
    for table in re.findall(r"^[ \t]*\{\|[^\n]*\n(.*?)^[ \t]*\|\}", section[1], re.M | re.S):
        headers, contestants = [], []
        for row in table_rows(table):
            name = SORT_NAME.search(" ".join(row.values()))
            if not name:
                if not contestants:
                    headers.append(row)
                continue
            if not contestants:
                original, tribes, placement, day_col = contestant_columns(headers)
            start = tribes_in(row.get(original, ""))
            tribe_list = [t for col in tribes for t in tribes_in(row.get(col, ""))] or start
            day = re.fullmatch(r"(?:Day\s*)?(\d+)", plain_text(row.get(day_col, "")), re.I)
            contestants.append({
                "first": name[1].strip(),
                "last": name[2].strip(),
                "originalTribe": start[0] if start else None,
                "tribe": tribe_list[-1] if tribe_list else None,
                "finish": placement_text(row.get(placement, "")),
                "day": int(day[1]) if day else None,
            })
        if contestants:
            return contestants
    return []


def status_from_finish(finish):
    if not finish:
        return "active"
    f = finish.lower()
    if "sole survivor" in f:
        return "winner"
    if re.search(r"\brunners?[- ]ups?\b", f):
        return "finalist"
    if "evacuated" in f:
        return "medevac"
    if re.search(r"\bquit\b", f):
        return "quit"
    # "Withdrew from jury" (e.g. Brady) was voted out but is not on the jury
    if re.search(r"\bjury\b", f) and "withdrew" not in f:
        return "jury"
    return "voted_out"


def parse_episodes(wikitext):
    """Return [(episode_number, first_day, last_day)] for aired episodes."""
    episodes = []
    for block in re.findall(r"\{\{#invoke:Episode list\|sublist(.*?)\n\}\}", wikitext, re.S):
        num = re.search(r"EpisodeNumber2\s*=\s*(\d+)", block)
        aux1 = re.search(r"Aux1\s*=\s*([^\n]*)", block)
        # Strip wrappers like {{nowrap|Days 12–14}} before matching
        days = aux1 and re.match(r"Days?\s*(\d+)(?:\s*[–-]\s*(\d+))?", plain_text(aux1.group(1)))
        if num and days:
            first = int(days.group(1))
            episodes.append((int(num.group(1)), first, int(days.group(2) or first)))
    return episodes


def episode_for_day(day, episodes):
    if day is None:
        return None
    for num, _, last in episodes:
        if last == day:
            return num
    for num, first, last in episodes:
        if first <= day <= last:
            return num
    return None


def main():
    dry_run = "--dry-run" in sys.argv
    allow_revive = "--allow-revive" in sys.argv
    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    try:
        title, wikitext, rows = fetch_season(wiki_title(data))
    except (OSError, HTTPException, ValueError) as exc:
        sys.exit(f"ERROR: {exc}")
    if not rows:
        notice = "Wikipedia has no Contestants table."
        if all(c.get("status") == "active" for c in data["castaways"]):
            print(f"{notice} Skipping the pre-season sync.")
            return
        sys.exit(f"ERROR: {notice} Cannot sync a season with recorded results.")
    episodes = parse_episodes(wikitext)

    by_last = {c["wikiLastName"].lower(): c for c in data["castaways"]}
    by_first = {c["shortName"].lower(): c for c in data["castaways"]}
    matches, revivals, protected = [], [], []
    for row in rows:
        castaway = by_last.get(row["last"].lower()) or by_first.get(row["first"].lower())
        if not castaway:
            print(f"WARN: no castaway matches Wikipedia row {row['first']} {row['last']}")
            continue
        status = status_from_finish(row["finish"])
        matches.append((row, castaway, status))
        if status == "active" and castaway.get("status", "active") != "active":
            if castaway.get("manualOverride"):
                protected.append(castaway)
            elif castaway not in revivals:
                revivals.append(castaway)

    if len(matches) < math.ceil(0.85 * len(data["castaways"])):
        sys.exit(f"ERROR: only matched {len(matches)} contestant rows; Wikipedia layout may have changed")

    # Check the whole batch before touching any results, including unrelated new exits.
    if revivals and not allow_revive:
        if len(revivals) > MAX_REVIVALS:
            sys.exit(f"ERROR: Wikipedia would return {len(revivals)} castaways to active; refusing to sync.")
        revised = latest_revision_time(title)
        if revised is None or datetime.now(timezone.utc) - revised < REVISION_WAIT:
            reason = ("could not verify the latest revision time" if revised is None
                      else "the latest revision is less than 30 minutes old")
            for castaway in revivals:
                print(f"::warning::Wikipedia would return {castaway['shortName']} to active; "
                      f"keeping the existing result because {reason}.")
            protected.extend(revivals)

    reserved_orders = {c["bootOrder"] for c in protected if c.get("bootOrder") is not None}
    boot_order, changes = 0, []
    for row, castaway, status in matches:
        preserve = castaway in protected
        # Wikipedia lists contestants in finish order, earliest out first
        if status != "active" or (preserve and castaway.get("bootOrder") is None):
            boot_order += 1
            # Keep an existing exit's number even if an incomplete edit moved its row.
            while boot_order in reserved_orders:
                boot_order += 1
        if preserve:
            continue
        update = {
            "originalTribe": row["originalTribe"] or castaway["originalTribe"],
            "tribe": row["tribe"] or castaway["tribe"],
            "status": status,
            "finish": row["finish"],
            "day": row["day"],
            "episodeOut": episode_for_day(row["day"], episodes) if status != "active" else None,
            "bootOrder": boot_order if status != "active" else None,
        }
        for tribe in (update["originalTribe"], update["tribe"]):
            if tribe and tribe not in data["tribes"]:
                data["tribes"][tribe] = {"name": tribe.title(), "color": None, "meaning": None}
                changes.append(f"new tribe: {tribe}")
        if castaway.get("manualOverride"):
            continue
        for field in SYNCED_FIELDS:
            if castaway.get(field) != update[field]:
                changes.append(f"{castaway['shortName']}.{field}: {castaway.get(field)!r} -> {update[field]!r}")
                castaway[field] = update[field]

    aired = re.search(r"num_episodes\s*=\s*(\d+)", wikitext)
    if aired and int(aired.group(1)) != data.get("episodesAired"):
        changes.append(f"episodesAired: {data.get('episodesAired')} -> {aired.group(1)}")
        data["episodesAired"] = int(aired.group(1))

    if not changes:
        print("No changes.")
        return
    print("\n".join(changes))
    if dry_run:
        return
    data["lastUpdated"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    DATA_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
