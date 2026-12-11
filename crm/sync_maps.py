"""Adds brand-new restaurants from a fresh map sweep into the CRM, without touching
any restaurant already there. Existing rows keep their status, owner, contact edits
and notes untouched, even if the map data for them has since changed.

Run after a sweep + export:
    .venv\\Scripts\\python.exe -m phoenix_leads collect --source osm --area las-vegas-valley
    .venv\\Scripts\\python.exe -m phoenix_leads export --csv out/leads.csv
    .venv\\Scripts\\python.exe crm\\sync_maps.py --dry-run      # shows what would be added, changes nothing
    .venv\\Scripts\\python.exe crm\\sync_maps.py

A row is skipped (not added) when the CRM already has it: by TomTom or Geoapify ID, or, for places that have
neither (found only on OpenStreetMap, Google or Apple), by the same phone number or street address together
with a matching name. Chains, closed places, casinos and food trucks in the CSV are skipped too: the export
leaves rows from older exports in the CSV, and those may predate today's filters.
"""
import csv
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from phoenix_leads.merge import NOT_A_LEAD_WORDS, VENUE_WORDS, clean_text, name_score, street_key  # noqa: E402
from migrate import connect  # noqa: E402

CSV = ROOT / "out" / "leads.csv"


def _phone(value: str) -> str:
    d = re.sub(r"\D", "", value or "")[-10:]
    return d if len(d) == 10 else ""


def _already_in_crm(row: dict, by_phone: dict, by_street: dict) -> bool:
    """Same restaurant as one the CRM has, judged by name plus phone or street address."""
    name, phone = row["Name"], _phone(row.get("Phone", ""))
    if phone and any(name_score(name, other) >= 0.8 for other in by_phone.get(phone, [])):
        return True
    key = street_key({"address": row.get("Address", "")})
    zip5 = (row.get("ZIP") or "")[:5]
    return bool(key) and any(name_score(name, other) >= 0.8 for other in by_street.get((key, zip5), []))


def plan_new(csv_rows: list[dict], have_tt: set, have_ga: set, crm_places: list[tuple]) -> list[dict]:
    """Which CSV rows are new to the CRM. `crm_places` is (name, phone, address, zip) of every restaurant in it."""
    by_phone: dict[str, list[str]] = {}
    by_street: dict[tuple, list[str]] = {}

    def remember(name, phone, address, zip_code) -> None:
        if _phone(phone):
            by_phone.setdefault(_phone(phone), []).append(name)
        key = street_key({"address": address or ""})
        if key:
            by_street.setdefault((key, (zip_code or "")[:5]), []).append(name)

    for place in crm_places:
        remember(*place)
    have_tt, have_ga = set(have_tt), set(have_ga)
    new = []
    for row in csv_rows:
        name = clean_text(row.get("Name", ""))
        tt, ga = row.get("TomTom ID") or None, row.get("Geoapify ID") or None
        if not name or row.get("Chain", "").strip().lower() == "yes":
            continue
        if "closed" in (row.get("Business Status") or "").lower():
            continue
        if VENUE_WORDS.search(name) or NOT_A_LEAD_WORDS.search(name):
            continue
        if (tt and tt in have_tt) or (ga and ga in have_ga):
            continue   # already in the CRM; map data may have changed, but we never overwrite a live lead
        row = {**row, "Name": name}
        if _already_in_crm(row, by_phone, by_street):
            continue
        new.append(row)
        if tt:
            have_tt.add(tt)
        if ga:
            have_ga.add(ga)
        remember(name, row.get("Phone"), row.get("Address"), row.get("ZIP"))   # so a repeat in the CSV is not added twice
    return new


def map_positions() -> dict:
    """(source, id) -> (lat, lng) from the map tool's database, opened read-only (a sweep may be writing to it)."""
    db = sqlite3.connect(f"file:{(ROOT / 'data' / 'leads.db').as_posix()}?mode=ro", uri=True, timeout=30)
    try:
        return {(s, i): (lat, lng) for s, i, lat, lng in
                db.execute("SELECT source, source_id, lat, lng FROM places WHERE source IN ('tomtom', 'geoapify')")}
    finally:
        db.close()


def main() -> None:
    dry = "--dry-run" in sys.argv
    if not CSV.exists():
        sys.exit(f"{CSV} not found: run the export first (see the top of this file).")
    with CSV.open(newline="", encoding="utf-8-sig") as f:
        csv_rows = list(csv.DictReader(f))

    with connect() as pg:
        have_tt = {r[0] for r in pg.execute("SELECT tomtom_id FROM restaurants WHERE tomtom_id IS NOT NULL")}
        have_ga = {r[0] for r in pg.execute("SELECT geoapify_id FROM restaurants WHERE geoapify_id IS NOT NULL")}
        crm_places = pg.execute("SELECT name, phone, address, zip FROM restaurants").fetchall()
        new = plan_new(csv_rows, have_tt, have_ga, crm_places)

        if dry:
            print(f"Would add {len(new)} new restaurant(s) from {CSV}.")
            for row in new[:8]:
                print(f"  {row['Name'][:40]:40s} {row.get('Address', '')[:32]:32s} ({row.get('Found On', '')})")
            return

        pos = map_positions()
        with pg.cursor() as cur:
            for row in new:
                tt, ga = row.get("TomTom ID") or None, row.get("Geoapify ID") or None
                lat, lng = pos.get(("tomtom", tt)) or pos.get(("geoapify", ga)) or (None, None)
                found_on = row.get("Found On") or ""
                rid = cur.execute(
                    "INSERT INTO restaurants(name, phone, cuisine, address, city, zip, website, hours, "
                    "found_on, tomtom_id, geoapify_id, lat, lng) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "RETURNING id",
                    (row["Name"], row.get("Phone", ""), row.get("Cuisine", ""), row.get("Address", ""), row.get("City", ""),
                     row.get("ZIP", ""), row.get("Website", ""), row.get("Hours", ""), found_on, tt, ga, lat, lng)).fetchone()[0]
                cur.execute("INSERT INTO activities(restaurant_id, type, body) VALUES (%s, 'import', %s)",
                            (rid, f"Found on the map sweep ({found_on})." if found_on else "Found on the map sweep."))
        pg.commit()
    print(f"Added {len(new)} new restaurant(s) from {CSV}.")


if __name__ == "__main__":
    main()
