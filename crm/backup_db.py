"""Backs up the live Supabase CRM database to this computer.

Writes every row of every table to CSV, zips them with a timestamp, and deletes
local backups older than KEEP_DAYS. Read-only: it never changes the database.

Run by hand:
    .venv\\Scripts\\python.exe crm\\backup_db.py

Set up to run on its own (weekly, Sunday 3am) with Windows Task Scheduler:
    .venv\\Scripts\\python.exe crm\\backup_db.py --install-weekly-task

To restore a table from a backup, open the CSV in the free app "DB Browser for
SQLite" or a spreadsheet; re-loading it into Supabase is a manual, one-table-
at-a-time job, by design, so a bad restore can't silently overwrite good data.
"""
import argparse
import csv
import re
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent))
from migrate import connect  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BACKUP_DIR = ROOT / "data" / "backups"
TABLES = ["users", "restaurants", "activities", "messages", "reminders"]
KEEP_DAYS = 90   # local disk space is cheap; this is "undo a mistake", not long-term archival


def backup_date(path: Path) -> datetime:
    """When a backup was made, read from its name ('crm-backup-2026-12-09_2218[05].zip'). The file's own date is only
    the fallback: copying or restoring a backup folder resets it and would make every old backup look new."""
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})_(\d{2})(\d{2})(\d{2})?", path.name)
    if m:
        y, mo, d, h, mi, sec = (int(g) if g else 0 for g in m.groups())
        try:
            return datetime(y, mo, d, h, mi, sec)
        except ValueError:
            pass
    return datetime.fromtimestamp(path.stat().st_mtime)


def delete_old_backups(keep: Path, now: datetime | None = None, keep_days: int = KEEP_DAYS) -> int:
    """Removes backups made more than `keep_days` ago, never the one just made. Returns how many."""
    cutoff = (now or datetime.now()) - timedelta(days=keep_days)
    removed = 0
    for old in BACKUP_DIR.glob("crm-backup-*.zip"):
        if old != keep and backup_date(old) < cutoff:
            old.unlink()
            removed += 1
    return removed


def run_backup() -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")   # seconds too: two runs in one minute must not overwrite each other
    work = BACKUP_DIR / f"_tmp_{stamp}"
    work.mkdir(exist_ok=True)
    counts = {}
    zip_path = BACKUP_DIR / f"crm-backup-{stamp}.zip"
    try:
        with connect() as pg:
            # One snapshot for all five tables: without it a row added between two reads (a restaurant and its
            # notes, say) could be in one CSV and missing from the other.
            pg.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
            pg.read_only = True
            for table in TABLES:
                cur = pg.execute(f"SELECT * FROM {table} ORDER BY id")
                cols = [d.name for d in cur.description]
                rows = cur.fetchall()
                with (work / f"{table}.csv").open("w", newline="", encoding="utf-8-sig") as f:
                    w = csv.writer(f)
                    w.writerow(cols)
                    w.writerows(rows)
                counts[table] = len(rows)

        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
            for csv_file in sorted(work.glob("*.csv")):
                z.write(csv_file, csv_file.name)
        with zipfile.ZipFile(zip_path) as z:   # a broken zip must not be allowed to push out the old good ones
            bad = z.testzip()
            if bad or len(z.namelist()) != len(TABLES):
                raise RuntimeError(f"backup zip is incomplete ({bad or 'missing table'}); old backups were kept")
    except BaseException:
        zip_path.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)

    removed = delete_old_backups(zip_path)

    print(f"Backed up: {', '.join(f'{t} {n}' for t, n in counts.items())}")
    print(f"Saved to {zip_path}")
    if removed:
        print(f"Removed {removed} backup(s) older than {KEEP_DAYS} days.")
    return zip_path


def install_weekly_task() -> None:
    """Registers a Windows Task Scheduler job: every Sunday at 3am, run this script."""
    python = ROOT / ".venv" / "Scripts" / "python.exe"
    script = Path(__file__).resolve()
    cmd = (
        'schtasks /create /tn "Phoenix CRM backup" /sc weekly /d SUN /st 03:00 '
        f'/tr "\\"{python}\\" \\"{script}\\"" /f'
    )
    result = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    print(result.stdout.strip() or result.stderr.strip())
    if result.returncode != 0:
        print("Could not create the scheduled task (see above). You can still run this script by hand.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--install-weekly-task", action="store_true",
                     help="Register a Windows Task Scheduler job to run this backup every Sunday at 3am")
    args = ap.parse_args()
    if args.install_weekly_task:
        install_weekly_task()
    else:
        run_backup()
