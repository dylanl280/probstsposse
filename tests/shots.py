"""Takes the standard screenshots: 375, 768 and 1440px wide, in the dark and Day themes.

Usage: python tests/shots.py [section] [--full] [--season N] [--out FOLDER]

  python tests/shots.py                 the top of the page
  python tests/shots.py standings       scrolled to a section (standings, draft, tribes,
                                        boot-order, cast, rules)
  python tests/shots.py --full          the whole page
  python tests/shots.py --season 51     the saved Season 51 draft

They go in screenshots/, which git ignores. Animations are off, so pictures of the same
page are comparable.
"""

import argparse
import threading
from pathlib import Path

from browser import Browser
from serve import ROOT, Server

WIDTHS = (375, 768, 1440)


def main():
    parser = argparse.ArgumentParser(description="Take the standard screenshots.")
    parser.add_argument("section", nargs="?")
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--season", type=int)
    parser.add_argument("--out", type=Path, default=ROOT / "screenshots")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    with Server() as server, Browser() as browser:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser.reduced_motion(True)
        for width in WIDTHS:
            for theme in ("dark", "light"):
                browser.size(width, 900)
                browser.open(f"{server.url}?theme={theme}" + (f"&season={args.season}" if args.season else ""))
                if args.section:
                    browser.js(f"document.getElementById({args.section!r}).scrollIntoView({{ behavior: 'instant' }})")
                # Photos load as they are scrolled to; a picture needs them now
                browser.js("""document.querySelectorAll("img").forEach((img) => { img.loading = "eager"; });
                              await Promise.all([...document.images].map((img) => img.decode().catch(() => {})));""")
                name = "-".join(filter(None, [args.season and f"s{args.season}", args.section or ("full" if args.full else "top"), str(width), theme]))
                browser.screenshot(args.out / f"{name}.png", full_page=args.full)
                print(args.out / f"{name}.png")
        server.shutdown()


if __name__ == "__main__":
    main()
