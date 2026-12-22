# Working on Probst's Posse

Instructions for every coding agent (Claude, Codex) working in this repo. The README explains
what the site is and how the sync works.

## Rules

1. **Never push to or merge into `main` without the owner's explicit OK.** A push to `main`
   deploys the live site straight away. Work on a branch: `claude/*` or `codex/*`.
2. Ask before pushing a branch or opening a pull request, too. Never merge one yourself.
3. **Show visual changes before committing them.** Run a local preview, give the owner the
   link, and wait for approval.
4. Stage files by name, never with `git add -A`. Leave `.vscode/` and `HANDOVER.md` out.
5. Keep the current design unless the owner asks for a change.
6. Keep the owner's name, email and local paths out of commits, pull requests and anything
   sent to outside services.
7. When something here or in a plan looks wrong, say so instead of working around it.

## Decisions that are settled

- No libraries, no build step, no npm. Plain JavaScript and CSS, and Python's standard library.
- The dark theme is the default. The Day theme comes from the toggle or `?theme=light`.
- The torch-snuffing ceremony plays by itself once per new exit. Sound is off by default.
- `html.still` (reduced motion, or the footer switch) stops every animation.
- Scoring is frozen: don't change what `computeStandings`, `longevity`, `seasonOver`,
  `rankLabel` or `ordinal` in `js/app.js` return.
- Text files use LF line endings.

## Who owns what

Two agents may be working at once, so stay inside your own files. If another agent's file
needs a change, describe it in your report under "Notes for Claude" or "Notes for Codex".

| Owner | Files |
|---|---|
| Claude | `index.html`, `css/`, `js/`, `.github/`, `scripts/sync.sh`, `AGENTS.md`, `CLAUDE.md`, everything in `tests/` not listed below |
| Codex | `data/`, `images/`, `scripts/*.py`, `README.md`, `tests/test_update_status.py`, `tests/fixtures/` |

- `data/castaways.json` is written by the scraper. Don't edit it by hand unless the owner asks.
- Codex works in the main folder. Claude works in its own git worktree beside it. Never switch
  branches, stash or reset in the other agent's folder.
- Review each other's branches from an exported copy (`git archive`), without changing them.

## Preview

    python tests/serve.py 8765      # Codex
    python tests/serve.py 8766      # Claude

Then open the address it prints. Don't use `python -m http.server`: it refuses files when
several pages load at once, and the page then looks broken.

## Test

    python -m unittest discover -s tests

Run this before every commit. It needs Edge or Chrome, and it checks the page in a real
browser at widths from 320 to 1440px. Pull requests run the same tests.

- A bug fix comes with a test that fails without the fix.
- For a visual change, also run `python tests/shots.py <section>` and look at the pictures:
  375, 768 and 1440px, in both themes.
- For a scraper change, `python scripts/update_status.py --dry-run` shows what it would write.

The Season 51 result must never change: Sharonda won and nobody drafted her, so **Kiah** is
champion on points. Then Jude, Surya, Allie Scott, Dylan, Melissa, Allie Salvucci, Ellie.
Kiah and Jude have 1 point each and everyone else has 0.

## When a branch is done

Report the branch and commit, what changed, how it was checked, what is still open, and any
notes for the other agent. Say plainly what you did not or could not test.
