"""Command line: python -m phoenix_leads <command> ...   (run with --help for details)"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import config
from .config import AREAS, CATEGORIES, SKU_LIMITS, env, resolve_path
from .db import Budget, Store, period_for
from .export import push_to_sheet, write_csv
from .geo import grid
from .merge import build_leads
from .models import SourceError
from .scanner import run_scan, scan_id


def _store(args) -> Store:
    path = Path(args.db) if args.db else config.DEFAULT_DB
    return Store(path)


def make_source(name: str, args, area):
    category = CATEGORIES[args.category]
    if name == "google":
        key = env("GOOGLE_PLACES_API_KEY")
        if not key:
            sys.exit("GOOGLE_PLACES_API_KEY is not set. Add it to .env (see README).")
        from .sources.google_places import GooglePlacesSource
        return GooglePlacesSource(key, category, mode=args.fields)
    if name == "apple":
        team, kid = env("APPLE_TEAM_ID"), env("APPLE_KEY_ID")
        key_path = resolve_path(env("APPLE_PRIVATE_KEY_PATH"))
        if not (team and kid and key_path):
            sys.exit("APPLE_TEAM_ID, APPLE_KEY_ID and APPLE_PRIVATE_KEY_PATH must be set in .env (see README).")
        if not key_path.exists():
            sys.exit(f"Apple private key not found at {key_path}")
        from .sources.apple_maps import AppleMapsSource
        return AppleMapsSource(team, kid, key_path, category)
    if name == "geoapify":
        key = env("GEOAPIFY_API_KEY")
        if not key:
            sys.exit("GEOAPIFY_API_KEY is not set. Add it to .env (see README).")
        from .sources.geoapify import GeoapifySource
        return GeoapifySource(key, category)
    if name == "tomtom":
        key = env("TOMTOM_API_KEY")
        if not key:
            sys.exit("TOMTOM_API_KEY is not set. Add it to .env (see README).")
        from .sources.tomtom import TomTomSource
        return TomTomSource(key, category)
    if name == "osm":
        from .sources.openstreetmap import OpenStreetMapSource
        return OpenStreetMapSource(category)
    if name == "mock":
        from .sources.mock import MockSource
        return MockSource(area)
    raise ValueError(name)


def cmd_areas(args) -> None:
    print("Areas:")
    for a in AREAS.values():
        print(f"  {a.name:<18} {a.label}")
    print("\nCategories:")
    for c in CATEGORIES.values():
        print(f"  {c.name:<18} Google type '{c.google_type}', Apple category '{c.apple_poi}'")


def cmd_collect(args) -> None:
    area = AREAS[args.area]
    sources = ["google", "tomtom", "geoapify", "osm", "apple"] if args.source == "all" else [args.source]
    if args.source == "mock" and not args.db:
        args.db = str(config.DEMO_DB)   # never mix sample rows into the real database
        print(f"mock source: using the demo database {args.db}")

    if args.dry_run:
        from .sources.apple_maps import AppleMapsSource
        from .sources.google_places import GooglePlacesSource
        from .sources.mock import MockSource
        from .sources.geoapify import GeoapifySource
        from .sources.openstreetmap import OpenStreetMapSource
        from .sources.tomtom import TomTomSource
        classes = {"google": GooglePlacesSource, "apple": AppleMapsSource, "osm": OpenStreetMapSource,
                   "geoapify": GeoapifySource, "tomtom": TomTomSource, "mock": MockSource}
        for name in sources:
            size = classes[name].start_cell_m
            cells = grid(area, size)
            print(f"[{name}] {area.label}: {len(cells)} starting blocks of about {size / 1000:g} km. "
                  f"Busy blocks split into smaller ones, so expect more requests than that.")
        return

    store = _store(args)
    try:
        for name in sources:
            mode = args.fields if name == "google" else "standard"
            try:
                source = make_source(name, args, area)
            except SystemExit as exc:
                if args.source != "all":
                    raise
                print(f"[{name}] skipped: {exc}")   # e.g. no Apple account yet: run Google alone
                continue
            budget = Budget(store, max_requests=args.max_requests, allow_paid=args.allow_paid)
            try:
                report = run_scan(store, source, area, CATEGORIES[args.category], mode, budget,
                                  log=(lambda s: None) if args.quiet else print)
            except SourceError as exc:
                print(f"\n[{name}] stopped by an API error: {exc}")
                continue
            print(f"\n[{name}] {report.cells_searched} blocks searched, {report.cells_split} split, "
                  f"{report.places_new} new places ({report.places_seen} seen), {report.requests} requests.")
            if report.cells_capped:
                print(f"[{name}] {report.cells_capped} very dense blocks hit the result limit; a few places there may be missing.")
            if report.finished:
                print(f"[{name}] sweep complete.")
            else:
                print(f"[{name}] paused: {report.stopped_reason}. Run the same command again to continue.")
    finally:
        store.close()


def cmd_status(args) -> None:
    store = _store(args)
    try:
        counts = store.place_counts()
        print(f"Database: {store.path}")
        print("Places stored:", ", ".join(f"{k} {v}" for k, v in counts.items()) or "none yet")
        print("\nSweeps:")
        rows = store.scan_summary()
        if not rows:
            print("  none yet")
        for r in rows:
            state = "complete" if not r["pending"] else f"{r['pending']} blocks left"
            capped = f", {r['capped']} capped" if r["capped"] else ""
            print(f"  {r['scan']:<45} {r['done'] or 0} done, {r['split'] or 0} split, {state}{capped}")
        print("\nFree-tier usage counted by this tool:")
        for sku, lim in SKU_LIMITS.items():
            used = store.usage(period_for(sku), sku)
            when = "today" if lim.period == "day" else "this month"
            print(f"  {sku:<26} {used:>6} / {lim.free} {when} (stops at {lim.guard})")
    finally:
        store.close()


def cmd_export(args) -> None:
    store = _store(args)
    try:
        rows = store.places(args.category)
    finally:
        store.close()
    if args.area:
        a = AREAS[args.area]
        rows = [r for r in rows if a.south <= r["lat"] <= a.north and a.west <= r["lng"] <= a.east]
    leads = build_leads(rows, include_closed=args.include_closed)
    chains = sum(l.chain for l in leads)
    if not args.include_chains:
        leads = [l for l in leads if not l.chain]
        print(f"Left out {chains} chain locations (use --include-chains to keep them).")
    from collections import Counter
    by_source = Counter(l.found_on for l in leads)
    detail = ", ".join(f"{n} {label}" for label, n in by_source.most_common())
    print(f"{len(leads)} leads ({detail}).")

    csv_path = Path(args.csv) if args.csv else config.DEFAULT_CSV
    n = write_csv(leads, csv_path)
    print(f"CSV: {csv_path} ({n} rows)")

    if args.sheet:
        sheet_id = env("GOOGLE_SHEET_ID")
        creds = resolve_path(env("GOOGLE_SERVICE_ACCOUNT_FILE"))
        if not (sheet_id and creds):
            sys.exit("GOOGLE_SHEET_ID and GOOGLE_SERVICE_ACCOUNT_FILE must be set in .env (see README).")
        if not creds.exists():
            sys.exit(f"Service account file not found at {creds}")
        n = push_to_sheet(leads, sheet_id, creds, tab=args.tab)
        print(f"Google Sheet updated: https://docs.google.com/spreadsheets/d/{sheet_id} ({n} rows in '{args.tab}')")


def cmd_reset(args) -> None:
    mode = args.fields if args.source == "google" else "standard"
    sid = scan_id(args.source, args.category, args.area, mode)
    store = _store(args)
    try:
        n = store.reset_scan(sid)
    finally:
        store.close()
    print(f"Cleared {n} blocks of sweep {sid}. Places already found are kept.")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="phoenix_leads", description="Collect restaurant leads for Phoenix POS.")
    p.add_argument("--db", help="SQLite database file (default data/leads.db)")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("areas", help="list the areas and business categories you can sweep").set_defaults(func=cmd_areas)

    c = sub.add_parser("collect", help="sweep an area and store what each source finds")
    c.add_argument("--source", choices=["geoapify", "tomtom", "osm", "google", "apple", "all", "mock"], default="all",
                   help="all = every source that is set up in .env (others are skipped)")
    c.add_argument("--area", choices=list(AREAS), default="strip-downtown")
    c.add_argument("--category", choices=list(CATEGORIES), default="restaurants")
    c.add_argument("--fields", choices=["basic", "full"], default="full",
                   help="Google only. basic: name/address/maps link (5,000 free/month). "
                        "full: adds phone, website, rating, hours, price (1,000 free/month).")
    c.add_argument("--max-requests", type=int, help="stop this run after this many API requests")
    c.add_argument("--allow-paid", action="store_true", help="do not stop at the free-tier guard (may cost money)")
    c.add_argument("--dry-run", action="store_true", help="show how many starting blocks, make no API calls")
    c.add_argument("--quiet", action="store_true", help="only print the summary")
    c.set_defaults(func=cmd_collect)

    s = sub.add_parser("status", help="show what is stored, sweep progress and free-tier usage")
    s.set_defaults(func=cmd_status)

    e = sub.add_parser("export", help="write leads to CSV and, with --sheet, to Google Sheets")
    e.add_argument("--category", choices=list(CATEGORIES), default="restaurants")
    e.add_argument("--area", choices=list(AREAS), help="only leads inside this area")
    e.add_argument("--csv", help="CSV path (default out/leads.csv)")
    e.add_argument("--sheet", action="store_true", help="also update the Google Sheet in .env")
    e.add_argument("--tab", default="Leads", help="sheet tab name (default Leads)")
    e.add_argument("--include-closed", action="store_true", help="keep permanently closed places")
    e.add_argument("--include-chains", action="store_true",
                   help="keep chain restaurants (default: independent restaurants only)")
    e.set_defaults(func=cmd_export)

    r = sub.add_parser("reset-sweep", help="forget a sweep's progress so it starts over (places are kept)")
    r.add_argument("--source", choices=["geoapify", "tomtom", "osm", "google", "apple", "mock"], required=True)
    r.add_argument("--area", choices=list(AREAS), required=True)
    r.add_argument("--category", choices=list(CATEGORIES), default="restaurants")
    r.add_argument("--fields", choices=["basic", "full"], default="full")
    r.set_defaults(func=cmd_reset)
    return p


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
