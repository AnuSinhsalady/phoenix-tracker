"""Copies the CRM database (data/crm.db) into Supabase.

Setup: put the Supabase connection string in .env as SUPABASE_DB_URL (see .env.example).
Run:   .venv\\Scripts\\python.exe crm\\push_supabase.py            (first time: creates the tables, copies everything)
       .venv\\Scripts\\python.exe crm\\push_supabase.py --replace  (wipes the Supabase tables and copies again)

This is a one-time move. Once the CRM app saves to Supabase, Supabase holds the real data:
running --replace after that would throw away everything typed into the CRM.
"""
import os
import sqlite3
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
TABLES = ["users", "restaurants", "activities", "messages", "reminders"]  # parents before children
BOOLEAN_COLS = {("restaurants", "do_not_contact")}


def main() -> None:
    load_dotenv(ROOT / ".env")
    url = os.environ.get("SUPABASE_DB_URL", "").strip()
    if not url:
        sys.exit("SUPABASE_DB_URL is missing from .env (see .env.example).")
    replace = "--replace" in sys.argv

    src = sqlite3.connect(ROOT / "data" / "crm.db")
    with psycopg.connect(url, connect_timeout=15) as pg:
        pg.execute((ROOT / "crm" / "schema_postgres.sql").read_text(encoding="utf-8"))
        existing = pg.execute("SELECT count(*) FROM restaurants").fetchone()[0]
        if existing and not replace:
            sys.exit(f"Supabase already has {existing} restaurants. Nothing copied. "
                     "Use --replace to wipe it and copy again (this deletes anything typed into the CRM).")
        if replace:
            pg.execute(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY")

        for table in TABLES:
            cols = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
            bools = [i for i, c in enumerate(cols) if (table, c) in BOOLEAN_COLS]
            rows = src.execute(f"SELECT {', '.join(cols)} FROM {table}").fetchall()
            with pg.cursor().copy(f"COPY {table} ({', '.join(cols)}) FROM STDIN") as copy:
                for row in rows:
                    row = list(row)
                    for i in bools:
                        row[i] = bool(row[i])
                    copy.write_row(row)
            # IDs were copied as-is, so move each ID counter past the highest one.
            pg.execute(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                       f"COALESCE((SELECT max(id) FROM {table}), 0) + 1, false)")
            print(f"  {table:12s} {len(rows):>6} rows copied")
    print("Done. Check them in Supabase > Table Editor.")


if __name__ == "__main__":
    main()
