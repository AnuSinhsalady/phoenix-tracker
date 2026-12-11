"""Keeps retrying an OpenStreetMap sweep until it finishes, instead of stopping the
first time the public Overpass servers are busy (which happens often and isn't
an error worth stopping for). Progress is saved after every block either way,
so this only saves you from having to notice and restart it by hand.

Run:
    .venv\\Scripts\\python.exe crm\\resweep_osm.py --area las-vegas-valley
"""
import argparse
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent   # `python -m phoenix_leads` only works from here
PYTHON = sys.executable
WAIT_S = 150          # the servers ask for "a few minutes"; this is a bit more
MAX_ATTEMPTS = 80      # ~3 hours of retrying, generous for a free, best-effort server


def blocks_left(area: str, category: str = "restaurants") -> int | None:
    out = subprocess.run([PYTHON, "-m", "phoenix_leads", "status"], capture_output=True, text=True,
                         encoding="utf-8", errors="replace", cwd=ROOT).stdout
    m = re.search(rf"osm:{re.escape(category)}:{re.escape(area)}:standard\s+\d+ done, \d+ split, (complete|(\d+) blocks left)", out)
    if not m:
        return None
    return 0 if m.group(1) == "complete" else int(m.group(2))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--area", default="las-vegas-valley")
    ap.add_argument("--category", default="restaurants")
    args = ap.parse_args()

    for attempt in range(1, MAX_ATTEMPTS + 1):
        left = blocks_left(args.area, args.category)
        if left == 0:
            print(f"Done: the {args.area} OpenStreetMap sweep is complete.")
            return
        stamp = datetime.now().strftime("%H:%M:%S")
        print(f"[{stamp}] attempt {attempt}: {left if left is not None else '?'} block(s) left, running collect...")
        r = subprocess.run([PYTHON, "-m", "phoenix_leads", "collect", "--source", "osm",
                             "--area", args.area, "--category", args.category], cwd=ROOT)
        if r.returncode == 0 and blocks_left(args.area, args.category) == 0:
            print(f"Done: the {args.area} OpenStreetMap sweep is complete.")
            return
        print(f"  stopped early (servers busy or a block failed); waiting {WAIT_S}s before trying again...")
        time.sleep(WAIT_S)
    print(f"Gave up after {MAX_ATTEMPTS} attempts. Progress is saved; run this again later to pick up where it left off.")


if __name__ == "__main__":
    main()
