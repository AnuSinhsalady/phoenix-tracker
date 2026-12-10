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
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from migrate import connect  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BACKUP_DIR = ROOT / "data" / "backups"
TABLES = ["users", "restaurants", "activities", "messages", "reminders"]
KEEP_DAYS = 90   # local disk space is cheap; this is "undo a mistake", not long-term archival


def run_backup() -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    work = BACKUP_DIR / f"_tmp_{stamp}"
    work.mkdir()
    counts = {}
    with connect() as pg:
        for table in TABLES:
            cur = pg.execute(f"SELECT * FROM {table} ORDER BY id")
            cols = [d.name for d in cur.description]
            rows = cur.fetchall()
            with (work / f"{table}.csv").open("w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(cols)
                w.writerows(rows)
            counts[table] = len(rows)

    zip_path = BACKUP_DIR / f"crm-backup-{stamp}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for csv_file in sorted(work.glob("*.csv")):
            z.write(csv_file, csv_file.name)
    shutil.rmtree(work)

    cutoff = datetime.now() - timedelta(days=KEEP_DAYS)
    removed = 0
    for old in BACKUP_DIR.glob("crm-backup-*.zip"):
        if old != zip_path and datetime.fromtimestamp(old.stat().st_mtime) < cutoff:
            old.unlink()
            removed += 1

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
