"""Local SQLite store: places found, scan progress (for resuming) and API usage."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .config import SKU_LIMITS
from .geo import Cell
from .models import BudgetExhausted, Place

SCHEMA = """
CREATE TABLE IF NOT EXISTS places (
    source TEXT NOT NULL,
    source_id TEXT NOT NULL,
    category TEXT NOT NULL,
    name TEXT, address TEXT, city TEXT, state TEXT, zip TEXT,
    lat REAL, lng REAL,
    phone TEXT, website TEXT, rating REAL, rating_count INTEGER,
    price_level TEXT, cuisine TEXT, business_status TEXT, hours TEXT, maps_url TEXT,
    raw TEXT,
    first_seen TEXT, last_seen TEXT,
    PRIMARY KEY (source, source_id)
);
CREATE TABLE IF NOT EXISTS cells (
    scan TEXT NOT NULL,
    cell_key TEXT NOT NULL,
    depth INTEGER NOT NULL,
    south REAL, west REAL, north REAL, east REAL,
    status TEXT NOT NULL,          -- pending | done | split
    result_count INTEGER,
    note TEXT,
    updated_at TEXT,
    PRIMARY KEY (scan, cell_key)
);
CREATE TABLE IF NOT EXISTS usage (
    period TEXT NOT NULL,
    sku TEXT NOT NULL,
    count INTEGER NOT NULL,
    PRIMARY KEY (period, sku)
);
"""

# Text fields: a later scan that lacks a field (e.g. a "basic" scan has no phone)
# must not wipe a value an earlier "full" scan stored.
_KEEP_IF_EMPTY = ["name", "address", "city", "state", "zip", "phone", "website",
                  "price_level", "cuisine", "business_status", "hours", "maps_url"]


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    # ---- places -------------------------------------------------------
    def upsert_place(self, p: Place, category: str) -> bool:
        """Insert or update one place. Returns True if it was new."""
        ts = now_iso()
        existed = self.conn.execute(
            "SELECT 1 FROM places WHERE source=? AND source_id=?", (p.source, p.source_id)
        ).fetchone() is not None
        updates = ", ".join(
            f"{c} = COALESCE(NULLIF(excluded.{c}, ''), places.{c})" for c in _KEEP_IF_EMPTY
        )
        self.conn.execute(
            f"""
            INSERT INTO places (source, source_id, category, name, address, city, state, zip,
                lat, lng, phone, website, rating, rating_count, price_level, cuisine,
                business_status, hours, maps_url, raw, first_seen, last_seen)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT (source, source_id) DO UPDATE SET
                {updates},
                lat = excluded.lat, lng = excluded.lng,
                rating = COALESCE(excluded.rating, places.rating),
                rating_count = COALESCE(excluded.rating_count, places.rating_count),
                raw = excluded.raw,
                last_seen = excluded.last_seen
            """,
            (p.source, p.source_id, category, p.name, p.address, p.city, p.state, p.zip,
             p.lat, p.lng, p.phone, p.website, p.rating, p.rating_count, p.price_level,
             p.cuisine, p.business_status, p.hours, p.maps_url, json.dumps(p.raw), ts, ts),
        )
        return not existed

    def places(self, category: str | None = None) -> list[sqlite3.Row]:
        if category:
            return self.conn.execute("SELECT * FROM places WHERE category=?", (category,)).fetchall()
        return self.conn.execute("SELECT * FROM places").fetchall()

    def place_counts(self) -> dict[str, int]:
        rows = self.conn.execute("SELECT source, COUNT(*) n FROM places GROUP BY source").fetchall()
        return {r["source"]: r["n"] for r in rows}

    # ---- scan progress -----------------------------------------------
    def scan_exists(self, scan: str) -> bool:
        return self.conn.execute("SELECT 1 FROM cells WHERE scan=? LIMIT 1", (scan,)).fetchone() is not None

    def add_cells(self, scan: str, cells: list[Cell]) -> None:
        ts = now_iso()
        self.conn.executemany(
            "INSERT OR IGNORE INTO cells (scan, cell_key, depth, south, west, north, east, status, updated_at)"
            " VALUES (?,?,?,?,?,?,?,'pending',?)",
            [(scan, c.key, c.depth, c.south, c.west, c.north, c.east, ts) for c in cells],
        )

    def next_pending(self, scan: str) -> Cell | None:
        # Deepest first: finish a dense block before moving on, so progress stays local.
        row = self.conn.execute(
            "SELECT * FROM cells WHERE scan=? AND status='pending' ORDER BY depth DESC, rowid LIMIT 1",
            (scan,),
        ).fetchone()
        if row is None:
            return None
        return Cell(row["south"], row["west"], row["north"], row["east"], row["depth"])

    def finish_cell(self, scan: str, cell: Cell, status: str, result_count: int, note: str = "") -> None:
        self.conn.execute(
            "UPDATE cells SET status=?, result_count=?, note=?, updated_at=? WHERE scan=? AND cell_key=?",
            (status, result_count, note, now_iso(), scan, cell.key),
        )

    def scan_summary(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            """SELECT scan,
                      SUM(status='done') AS done,
                      SUM(status='split') AS split,
                      SUM(status='pending') AS pending,
                      SUM(note='capped') AS capped
               FROM cells GROUP BY scan ORDER BY scan"""
        ).fetchall()

    def reset_scan(self, scan: str) -> int:
        cur = self.conn.execute("DELETE FROM cells WHERE scan=?", (scan,))
        self.conn.commit()
        return cur.rowcount

    # ---- usage ---------------------------------------------------------
    def usage(self, period: str, sku: str) -> int:
        row = self.conn.execute("SELECT count FROM usage WHERE period=? AND sku=?", (period, sku)).fetchone()
        return row["count"] if row else 0

    def add_usage(self, period: str, sku: str, n: int = 1) -> None:
        self.conn.execute(
            "INSERT INTO usage (period, sku, count) VALUES (?,?,?)"
            " ON CONFLICT (period, sku) DO UPDATE SET count = count + excluded.count",
            (period, sku, n),
        )
        self.conn.commit()

    def usage_rows(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM usage ORDER BY period DESC, sku").fetchall()

    def commit(self) -> None:
        self.conn.commit()


def period_for(sku: str, when: datetime | None = None) -> str:
    when = when or datetime.now(timezone.utc)
    limit = SKU_LIMITS.get(sku)
    if limit and limit.period == "day":
        return when.strftime("%Y-%m-%d")
    return when.strftime("%Y-%m")


class Budget:
    """Stops a run before it goes past the free-tier guard or the per-run request limit."""

    def __init__(self, store: Store, max_requests: int | None = None, allow_paid: bool = False):
        self.store = store
        self.max_requests = max_requests
        self.allow_paid = allow_paid
        self.used_this_run = 0       # requests made in this run (what --max-requests limits)

    def remaining(self, sku: str) -> int | None:
        """Free calls left for this SKU in the current period (None = no limit known)."""
        limit = SKU_LIMITS.get(sku)
        if limit is None:
            return None
        return max(0, limit.guard - self.store.usage(period_for(sku), sku))

    def require(self, sku: str, n: int = 1, requests: int | None = None) -> None:
        """Raise BudgetExhausted unless `n` more billing units of `sku` fit.

        `requests` is how many HTTP requests that is (defaults to `n`); the per-run
        --max-requests limit counts requests, the free-tier guard counts billing units."""
        reqs = n if requests is None else requests
        if self.max_requests is not None and self.used_this_run + reqs > self.max_requests:
            raise BudgetExhausted(f"reached this run's limit of {self.max_requests} requests")
        if self.allow_paid:
            return
        left = self.remaining(sku)
        if left is not None and left < n:
            limit = SKU_LIMITS[sku]
            raise BudgetExhausted(
                f"{sku}: free allowance guard reached ({limit.guard} of {limit.free} per {limit.period}). "
                f"Run again next {limit.period} to continue where it stopped, or pass --allow-paid."
            )

    def record(self, sku: str, n: int = 1, requests: int | None = None) -> None:
        self.used_this_run += n if requests is None else requests
        self.store.add_usage(period_for(sku), sku, n)
