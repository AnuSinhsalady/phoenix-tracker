"""crm/backup_db.py retention and crm/resweep_osm.py status parsing."""
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path

import backup_db as bk
import resweep_osm as rs


def test_backup_date_comes_from_the_file_name_not_the_file_date(tmp_path):
    old = tmp_path / "crm-backup-2026-01-02_0300.zip"
    old.write_bytes(b"x")                                    # file date is 'now', as after copying the folder
    assert bk.backup_date(old) == datetime(2026, 1, 2, 3, 0)
    assert bk.backup_date(tmp_path / "crm-backup-2026-12-09_221805.zip") == datetime(2026, 12, 9, 22, 18, 5)


def test_retention_removes_only_backups_older_than_90_days(tmp_path, monkeypatch):
    monkeypatch.setattr(bk, "BACKUP_DIR", tmp_path)
    names = ["crm-backup-2026-08-01_0300.zip",      # 131 days before 12-10: remove
             "crm-backup-2026-09-20_0300.zip",      # 81 days old: keep
             "crm-backup-2026-12-01_0300.zip",
             "crm-backup-2026-12-10_120000.zip"]    # the new one
    for n in names:
        (tmp_path / n).write_bytes(b"x")
    # files copied just now (date = now) must still be judged by the date in their names
    new = tmp_path / names[-1]
    assert bk.delete_old_backups(new, now=datetime(2026, 12, 10, 12, 0)) == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(names[1:])
    # never removes the backup it was told to keep, even if its name looks ancient
    assert bk.delete_old_backups(tmp_path / names[1], now=datetime(2030, 1, 1)) == 2
    assert [p.name for p in tmp_path.iterdir()] == [names[1]]


def test_blocks_left_reads_the_status_line(monkeypatch):
    out = ("Sweeps:\n  geoapify:restaurants:las-vegas-valley:standard    5 done, 2 split, complete\n"
           "  osm:restaurants:las-vegas-valley:standard                 3 done, 1 split, 4 blocks left\n"
           "  osm:restaurants:strip-downtown:standard                   1 done, 0 split, complete\n")
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(cmd, 0, stdout=out)

    monkeypatch.setattr(rs.subprocess, "run", fake_run)
    assert rs.blocks_left("las-vegas-valley") == 4
    assert rs.blocks_left("strip-downtown") == 0
    assert rs.blocks_left("las-vegas-city") is None
    assert Path(seen["cwd"]) == rs.ROOT                     # `python -m phoenix_leads` has to run from the project folder
