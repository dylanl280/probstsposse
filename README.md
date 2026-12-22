# Probst's Posse — Survivor 51 Draft Tracker

Live at **https://dylanl280.github.io/probstsposse/**

A static site (no build step, no database) that tracks our Survivor 51 draft.

## How it works

| File | What it holds |
|---|---|
| `data/draft.json` | Each player's winner pick and final three |
| `data/castaways.json` | Bios, photos, tribes and live status for all 21 castaways |
| `js/app.js` | Calculates standings and renders the page |
| `js/fx.js` | Animations. Optional: the page works without it, and it respects "reduce motion" |
| `js/council.js` | The torch-snuffing ceremony for each elimination, and its optional sound. Optional, like `fx.js` |
| `css/global.css` | Design tokens (Survivor palette, buff colors, dark and Day themes) and the main styles |
| `css/council.css` | Textures, the Boot Order "Tribal Council" band and the ceremony styles |
| `scripts/update_status.py` | Pulls statuses from the season's Wikipedia page in `data/castaways.json` |
| `scripts/freeze_season.py` | Saves a finished season's cast, draft and photos in the archive |
| `scripts/check_seasons.py` | Checks each archived season's files, picks, winner and photo paths |
| `scripts/sync.sh` | Decides how to run the scraper: once, or as the episode-night watcher |
| `.github/workflows/site.yml` | Starts the sync on a schedule and deploys to GitHub Pages |

Preview links: `?theme=light` or `?theme=dark` shows a theme without saving it, and
`?council=latest` (or `?council=<castaway id>`) replays a torch-snuffing ceremony.

## Seasons and the archive

The home page shows the season in `data/castaways.json` and `data/draft.json`.
For a past draft, use the season link in the nav. **Season 51 Draft** opens `?season=51`.

Each `?season=<n>` view uses a frozen copy of the data in `data/seasons/<n>/` and its own
photos in `images/seasons/<n>/`. The list lives in `data/seasons.json`. The scraper never
touches frozen seasons.

## Keeping statuses current

GitHub starts scheduled workflows late, often by hours, and skips most of them.
So the schedule is only a set of chances to start, and `scripts/sync.sh` does the timing:

- **Most of the week** an hourly run checks Wikipedia once and exits.
- **On Wednesdays** the first run to start (any time from 00:00 UTC, which is 7pm Eastern
  on Tuesday in winter) becomes a *watcher*. It stays alive and re-checks Wikipedia every
  5 minutes until Thursday 06:00 UTC (1am Eastern), handing over to a fresh run before
  GitHub's 6-hour job limit. Only one watcher runs at a time. Starting that early means a
  single scheduled run on Wednesday is enough to cover the episode.
- **In the off-season** scheduled runs don't check Wikipedia at all. That means before the
  `premiere` date in `data/castaways.json`, and once the season is saved in the archive.
  Runs you start by hand always check.

When a check finds a change it commits `data/castaways.json` and requests a deploy.
Open pages refresh their data every 5 minutes, or every minute while the watcher is
running (the page header shows "Live").

Sometimes a Wikipedia edit briefly makes someone who's out look active again. The scraper
waits until the page has gone 30 minutes without an edit before bringing them back. If it
can't check the latest edit time, it keeps their result. If more than two castaways would
come back at once, the whole sync stops without saving changes. Use `--allow-revive` only
for a correction the owner has checked. It skips both limits.

## Fixing a status by hand

If Wikipedia is wrong (or slow), edit `data/castaways.json` on GitHub and set
`"manualOverride": true` on that castaway so the sync won't overwrite your fix.

Statuses: `active`, `voted_out`, `jury`, `medevac`, `quit`, `finalist`, `winner`.

To force a sync now: **Actions → Sync statuses & deploy → Run workflow**, and pick a mode:

- `auto` (default): check once now, or become the watcher if it is Wednesday (UTC).
- `watch`: keep checking every 5 minutes for the number of minutes you enter. Use it for
  a finale or a special that airs on another night.
- `deploy`: redeploy the site without checking Wikipedia.

## Scoring

- Your winner pick wins the season → you win the draft.
- 1 point for each of your three picks who makes the final three.
- Tiebreaker: whoever's winner pick lasted longer. At the finale the runner-up beats the 2nd runner-up (jury votes).
- Still tied (the jury tied the two losing finalists): the better combined finish of all three picks.
- Nobody picked the winner → most points is champion.

## Starting Season 52

1. Run `python scripts/check_seasons.py` and look for `OK`. Open `?season=51` in the
   preview and check the standings, picks and photos before replacing anything.
2. Replace `data/castaways.json` with the new cast. Set `"season": 52`, `title`, `location`,
   `premiere`, `"source": "https://en.wikipedia.org/wiki/Survivor_52"` and `"episodesAired": 0`.
   List the new tribes in `tribes` by ID, with `name`, `color` and `meaning` for each.
   Set every castaway's `tribe` and `originalTribe` to their starting tribe's ID.
   Give every castaway `"status": "active"` and put their photos in `images/castaways/`.
3. Once step 1 passes, remove the Season 51 photos from `images/castaways/`. Keep any
   filenames Season 52 reuses. The archive has its own copies.
4. Replace `data/draft.json` with everyone's new picks.
5. Have Claude add the new buff colors to `css/global.css` and `TRIBE_COLORS` in `js/app.js`.
6. Have Claude update the `og:` tags and `<meta name="description">` in `index.html`.
   Social previews can't run JavaScript, so those tags stay hardcoded.
7. On GitHub, open **Actions → Sync statuses & deploy**. GitHub turns schedules off after
   60 days without activity in the repo. If you see an **Enable workflow** button, click it.
8. After the finale, run `python scripts/freeze_season.py 52 --finale <date>` with the
   finale date in `YYYY-MM-DD` format. Run `python scripts/check_seasons.py` again.
