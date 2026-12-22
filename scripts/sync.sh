#!/usr/bin/env bash
# Runs the Wikipedia scraper for the "sync" job in .github/workflows/site.yml.
#
# GitHub starts scheduled workflows late (often by hours) and skips most of them, so
# the schedule alone can't keep the site current on episode night. Instead:
#   - Most of the week a run syncs once and exits.
#   - The first run to start on Wednesday (UTC) becomes the "watcher": it stays alive
#     and re-checks Wikipedia every few minutes until early Thursday, handing over to a
#     fresh run before GitHub's 6-hour job limit. Starting that early means a single
#     scheduled run on Wednesday covers the episode. Only one watcher runs at a time.
#
# MODE=auto (default) picks between the two; MODE=watch watches for WATCH_MINUTES.
#
# Scheduled runs leave Wikipedia alone in the off-season: before the premiere, and once the
# season is saved in the archive. Runs started by hand always check.
set -euo pipefail

MODE="${MODE:-auto}"
WATCH_MINUTES="${WATCH_MINUTES:-180}"
INTERVAL="${INTERVAL:-300}"        # seconds between checks while watching
MAX_RUNTIME="${MAX_RUNTIME:-$((340 * 60))}"  # hand over before GitHub's 6-hour job limit
WORKFLOW="site.yml"
PYTHON="${PYTHON:-python3}"

# Watch duty in UTC: from the first run on Wednesday until Thursday 06:00
# (1am Eastern in winter; the show airs 8pm Eastern on Wednesdays).
WINDOW_CLOSES_HOUR=6

start=$(date -u +%s)
watch_until=0
checks_ok=0

if [ "$MODE" = "watch" ]; then
  watch_until=$((start + WATCH_MINUTES * 60))
else
  dow=$(date -u +%u)               # 3 = Wednesday, 4 = Thursday
  hour=$((10#$(date -u +%H)))
  if [ "$dow" = 3 ]; then
    watch_until=$(date -u -d "tomorrow 0$WINDOW_CLOSES_HOUR:00" +%s)
  elif [ "$dow" = 4 ] && [ "$hour" -lt "$WINDOW_CLOSES_HOUR" ]; then
    watch_until=$(date -u -d "today 0$WINDOW_CLOSES_HOUR:00" +%s)
  fi
fi

# Where the season in data/castaways.json stands:
#   upcoming   its premiere date hasn't come yet
#   on         the show is airing
#   decided    there's a winner, but Wikipedia may still correct the details
#   archived   it's in data/seasons.json, so its results are final
season_state() {
  "$PYTHON" - "$(date -u +%F)" <<'PY'
import json
import sys

def read(name):
    with open(f"data/{name}.json", encoding="utf-8") as file:
        return json.load(file)

cast = read("castaways")
if cast["season"] in [season["season"] for season in read("seasons")["seasons"]]:
    state = "archived"
elif any(castaway["status"] == "winner" for castaway in cast["castaways"]):
    state = "decided"
elif sys.argv[1] < cast["premiere"]:
    state = "upcoming"
else:
    state = "on"
print(state, end="")
PY
}

# Counts other sync runs that have been going for over 3 minutes. A one-off sync
# or a deploy finishes in well under a minute, so anything older is a watcher.
# $1 is an extra jq condition.
watchers() {
  gh run list --workflow "$WORKFLOW" --status in_progress --limit 20 --json databaseId,event,createdAt --jq '[.[] | select((.databaseId | tostring) != env.GITHUB_RUN_ID and .event != "push" and (now - (.createdAt | fromdateiso8601)) > 180 and '"$1"')] | length' || echo 0
}

# gh workflow run, retried: a lost request leaves the site stale or the watch unmanned
dispatch() {
  local attempt
  for attempt in 1 2 3; do
    gh workflow run "$WORKFLOW" --ref main "$@" && return 0
    [ "$attempt" = 3 ] || sleep 20
  done
  return 1
}

SITE_URL="https://dylanl280.github.io/probstsposse"

# Retry stale publishes on subsequent syncs. Give active deploys and recently
# completed attempts time to finish publishing before requesting another one.
heal_deploy() {
  local live pending
  live=$(curl -fsS --max-time 20 "$SITE_URL/data/castaways.json?t=$(date +%s)") || return 0
  if [[ "$live" == "$(<data/castaways.json)" ]]; then
    return 0
  fi

  if ! pending=$(gh run list --workflow "$WORKFLOW" --branch main --limit 30 \
    --json displayTitle,status,updatedAt \
    --jq 'any(.[]; .displayTitle == "Deploy site" and (.status != "completed" or (now - (.updatedAt | fromdateiso8601)) < 900))'); then
    echo "::warning::Could not check recent Pages deploys; the next sync will try again."
    return 0
  fi
  if [ "$pending" = true ]; then
    echo "The live castaway data differs from main and a deploy is active or recently finished."
    return 0
  fi
  if dispatch -f mode=deploy; then
    echo "The live castaway data differs from main: requested a fresh deploy."
  else
    echo "::warning::Could not request a fresh deploy; the next sync will try again."
  fi
}

sync_once() {
  git pull --quiet --rebase origin main || return 1
  if ! "$PYTHON" scripts/update_status.py; then
    git checkout --quiet -- data/castaways.json
    heal_deploy
    return 1
  fi
  checks_ok=$((checks_ok + 1))
  if git diff --quiet -- data/castaways.json; then
    heal_deploy
    return 0
  fi
  git add data/castaways.json
  git commit --quiet -m "Update castaway statuses from Wikipedia"
  # If someone else pushed in the meantime, drop this commit; the next check redoes it cleanly
  git push --quiet origin HEAD:main || { git reset --quiet --hard HEAD~1; return 1; }
  # A push made with the workflow's own token doesn't start a new run, so ask for the deploy
  if dispatch -f mode=deploy; then
    echo "Statuses changed: committed and requested a deploy."
  else
    echo "::error::Statuses were committed but the deploy request failed; run the workflow in deploy mode."
  fi
}

git config user.name "probstsposse-bot"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"

state=on
if [ "${GITHUB_EVENT_NAME:-}" = schedule ]; then
  # If the data can't be read, carry on as if the season is on: a wasted check does no harm
  state=$(season_state) || state=on
fi

if [ "$state" = upcoming ] || [ "$state" = archived ]; then
  echo "Off-season (the season is $state): not checking Wikipedia."
  heal_deploy
  exit 0
fi

if [ "$watch_until" -le "$start" ]; then
  sync_once
  exit 0
fi

if [ "$MODE" != "watch" ] && [ "$(watchers true)" != "0" ]; then
  echo "A watcher is already on duty; nothing to do."
  exit 0
fi

if [ "$state" = decided ]; then
  echo "The season has a winner, so one check is enough."
  sync_once
  exit 0
fi

echo "Watching Wikipedia every $((INTERVAL / 60)) min until $(date -u -d "@$watch_until" '+%a %H:%M UTC')."
while :; do
  sync_once || echo "::warning::Wikipedia check failed; trying again on the next pass"
  now=$(date -u +%s)
  if [ "$now" -ge "$watch_until" ]; then
    break
  fi
  if [ $((now - start)) -ge "$MAX_RUNTIME" ]; then
    left=$(( (watch_until - now + 59) / 60 ))
    if dispatch -f mode=watch -f minutes="$left"; then
      echo "Handing over to a fresh run for the remaining $left minutes."
    else
      echo "::error::Couldn't start the next watcher; the next scheduled run will take over."
    fi
    break
  fi
  # Sleep until the next check, but never past the end of duty or the handover
  nap=$INTERVAL
  for deadline in "$watch_until" "$((start + MAX_RUNTIME))"; do
    if [ $((deadline - now)) -lt "$nap" ]; then nap=$((deadline - now)); fi
  done
  sleep "$nap"
  # If two watchers ever start at once, the newer one steps aside
  if [ "$(watchers '.databaseId < (env.GITHUB_RUN_ID | tonumber)')" != "0" ]; then
    echo "An earlier watcher is already on duty; stepping aside."
    break
  fi
done

if [ "$checks_ok" = 0 ]; then
  echo "::error::Every Wikipedia check in this run failed."
  exit 1
fi
