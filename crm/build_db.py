"""Creates the CRM database (data/crm.db) from crm/schema.sql and loads restaurants from out/leads.csv.

Run:  .venv\\Scripts\\python.exe crm\\build_db.py
Safe to run again: restaurants already in the database are updated (matched by TomTom/Geoapify ID),
and their status, owner and notes are kept.
"""
import csv
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "crm.db"
CSV = ROOT / "out" / "leads.csv"
USERS = ["Victor", "Anu"]
STATUSES = {"New", "Contacted", "Interested", "Demo Booked", "Won", "Lost", "Not a Fit"}

# Map-data columns refreshed on every import. Status, owner, consent and notes are never overwritten.
DATA_COLS = ["name", "phone", "cuisine", "address", "city", "zip", "website", "hours", "found_on"]


def main() -> None:
    DB.parent.mkdir(exist_ok=True)
    db = sqlite3.connect(DB)
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript((ROOT / "crm" / "schema.sql").read_text(encoding="utf-8"))
    db.executemany("INSERT OR IGNORE INTO users(name) VALUES (?)", [(u,) for u in USERS])
    user_ids = {name: uid for uid, name in db.execute("SELECT id, name FROM users")}

    added = updated = 0
    with CSV.open(newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            values = {
                "name": row["Name"], "phone": row["Phone"], "cuisine": row["Cuisine"], "address": row["Address"],
                "city": row["City"], "zip": row["ZIP"], "website": row["Website"], "hours": row["Hours"],
                "found_on": row["Found On"],
            }
            tt, ga = row["TomTom ID"] or None, row["Geoapify ID"] or None
            found = db.execute("SELECT id FROM restaurants WHERE tomtom_id = ? OR geoapify_id = ?", (tt, ga)).fetchone()
            if found:
                sets = ", ".join(f"{c} = :{c}" for c in DATA_COLS)
                db.execute(f"UPDATE restaurants SET {sets}, updated_at = CURRENT_TIMESTAMP WHERE id = :id",
                           {**values, "id": found[0]})
                updated += 1
                continue
            status = row["Status"] if row["Status"] in STATUSES else "New"
            cur = db.execute(
                f"INSERT INTO restaurants({', '.join(DATA_COLS)}, status, assigned_to, tomtom_id, geoapify_id) "
                f"VALUES ({', '.join(':' + c for c in DATA_COLS)}, :status, :assigned, :tt, :ga)",
                {**values, "status": status, "assigned": user_ids.get(row["Assigned To"]), "tt": tt, "ga": ga})
            db.execute("INSERT INTO activities(restaurant_id, type, body) VALUES (?, 'import', ?)",
                       (cur.lastrowid, f"Imported from the lead sheet (found on {row['Found On']})"))
            added += 1
    db.commit()
    print(f"{DB.relative_to(ROOT)}: {added} restaurants added, {updated} updated")
    for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY rowid"):
        print(f"  {table:12s} {db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]:>6} rows")


if __name__ == "__main__":
    main()
