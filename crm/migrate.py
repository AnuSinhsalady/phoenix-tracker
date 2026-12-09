"""Applies database changes in crm/migrations/ to Supabase, oldest first. Each file runs once.

Run:  .venv\\Scripts\\python.exe crm\\migrate.py
Applied files are recorded in the schema_migrations table. A file that fails is undone completely.
After 001, restaurant map positions are filled in from data/leads.db (only where still empty).
"""
import os
import sqlite3
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


def connect() -> psycopg.Connection:
    load_dotenv(ROOT / ".env")
    url = os.environ.get("SUPABASE_DB_URL", "").strip()
    if not url:
        sys.exit("SUPABASE_DB_URL is missing from .env (see .env.example).")
    return psycopg.connect(url, connect_timeout=15)


def fill_coordinates(pg: psycopg.Connection) -> int:
    """Copies lat/lng from the map tool's database (data/leads.db) onto restaurants that have none."""
    src = sqlite3.connect(ROOT / "data" / "leads.db")
    pos = {(s, i): (lat, lng) for s, i, lat, lng in src.execute("SELECT source, source_id, lat, lng FROM places")}
    rows = pg.execute("SELECT id, tomtom_id, geoapify_id FROM restaurants WHERE lat IS NULL").fetchall()
    updates = []
    for rid, tt, ga in rows:
        p = pos.get(("tomtom", tt)) or pos.get(("geoapify", ga))
        if p:
            updates.append((p[0], p[1], rid))
    with pg.cursor() as cur:
        # Map positions aren't worth a timeline line: skip the change-logging trigger for this bulk fill.
        cur.execute("ALTER TABLE restaurants DISABLE TRIGGER restaurants_log_changes")
        cur.executemany("UPDATE restaurants SET lat = %s, lng = %s WHERE id = %s", updates)
        cur.execute("ALTER TABLE restaurants ENABLE TRIGGER restaurants_log_changes")
    return len(updates)


def main() -> None:
    with connect() as pg:
        pg.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
                        name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())""")
        pg.execute("ALTER TABLE schema_migrations ENABLE ROW LEVEL SECURITY")
        pg.execute("REVOKE ALL ON schema_migrations FROM anon, authenticated")
        pg.commit()
        done = {name for (name,) in pg.execute("SELECT name FROM schema_migrations")}
        todo = [f for f in sorted((ROOT / "crm" / "migrations").glob("*.sql")) if f.name not in done]
        if not todo:
            print("Database is up to date.")
        for f in todo:
            with pg.transaction():
                pg.execute(f.read_text(encoding="utf-8"))
                pg.execute("INSERT INTO schema_migrations(name) VALUES (%s)", (f.name,))
            print(f"  applied {f.name}")
        with pg.transaction():
            n = fill_coordinates(pg)
        if n:
            print(f"  map positions filled in for {n} restaurants")


if __name__ == "__main__":
    main()
