"""Adds brand-new restaurants from a fresh map sweep into the CRM, without touching
any restaurant already there. Existing rows keep their status, owner, contact edits
and notes untouched, even if the map data for them has since changed.

Run after a sweep + export:
    .venv\\.venv\\Scripts\\python.exe -m phoenix_leads collect --source osm --area las-vegas-valley
    .venv\\Scripts\\python.exe -m phoenix_leads export --csv out/leads.csv
    .venv\\Scripts\\python.exe crm\\sync_maps.py
"""
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from migrate import connect  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CSV = ROOT / "out" / "leads.csv"


def main() -> None:
    with connect() as pg:
        have_tt = {r[0] for r in pg.execute("SELECT tomtom_id FROM restaurants WHERE tomtom_id IS NOT NULL")}
        have_ga = {r[0] for r in pg.execute("SELECT geoapify_id FROM restaurants WHERE geoapify_id IS NOT NULL")}

        added = 0
        with CSV.open(newline="", encoding="utf-8-sig") as f, pg.cursor() as cur:
            for row in csv.DictReader(f):
                tt, ga = row.get("TomTom ID") or None, row.get("Geoapify ID") or None
                if (tt and tt in have_tt) or (ga and ga in have_ga):
                    continue   # already in the CRM; map data may have changed, but we never overwrite a live lead
                rid = cur.execute(
                    "INSERT INTO restaurants(name, phone, cuisine, address, city, zip, website, hours, "
                    "found_on, tomtom_id, geoapify_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "RETURNING id",
                    (row["Name"], row["Phone"], row["Cuisine"], row["Address"], row["City"], row["ZIP"],
                     row["Website"], row["Hours"], row["Found On"], tt, ga)).fetchone()[0]
                cur.execute("INSERT INTO activities(restaurant_id, type, body) VALUES (%s, 'import', %s)",
                            (rid, f"Found on the map sweep ({row['Found On']})."))
                if tt:
                    have_tt.add(tt)
                if ga:
                    have_ga.add(ga)
                added += 1
        pg.commit()
    print(f"Added {added} new restaurant(s) from {CSV}.")


if __name__ == "__main__":
    main()
