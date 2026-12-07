"""Sweeps an area block by block, splitting busy blocks, and saves progress so it can resume.

How the sweep works:
  1. Cover the area with a grid of blocks (about 2 km for Google, 1 km for Apple).
  2. Search each block. If the source hits its cap (Google: 20 results), the block may
     hold more, so split it into 4 smaller blocks and search those.
  3. A block at the minimum size that is still full gets one deeper search (Google Text
     Search, up to 60 results). If even that is full it is marked "capped".
  4. Every block's state is saved after it finishes, so a stopped run (Ctrl+C, free-tier
     guard, quota) picks up where it left off next time.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .config import Area, Category
from .db import Budget, Store
from .geo import grid
from .models import BudgetExhausted, Place
from .sources.base import Source


def scan_id(source: str, category: str, area: str, mode: str) -> str:
    return f"{source}:{category}:{area}:{mode}"


@dataclass
class ScanReport:
    scan: str
    cells_searched: int = 0
    cells_split: int = 0
    cells_capped: int = 0
    places_seen: int = 0
    places_new: int = 0
    requests: int = 0
    stopped_reason: str = ""
    finished: bool = False
    notes: list[str] = field(default_factory=list)


def _keep(area: Area, places: list[Place]) -> list[Place]:
    """Drop results outside the area (search circles reach a little past the edges)."""
    return [p for p in places
            if area.south <= p.lat <= area.north and area.west <= p.lng <= area.east]


def run_scan(store: Store, source: Source, area: Area, category: Category, mode: str,
             budget: Budget, log: Callable[[str], None] = print) -> ScanReport:
    sid = scan_id(source.name, category.name, area.name, mode)
    report = ScanReport(scan=sid)
    if not store.scan_exists(sid):
        cells = grid(area, source.start_cell_m)
        store.add_cells(sid, cells)
        store.commit()
        log(f"[{source.name}] new sweep of {area.label}: {len(cells)} starting blocks")
    else:
        log(f"[{source.name}] resuming sweep {sid}")

    start_requests = budget.used_this_run
    try:
        while True:
            cell = store.next_pending(sid)
            if cell is None:
                report.finished = True
                break
            result = source.search(cell, budget)
            places = list(result.places)
            status, note = "done", ""
            if result.saturated:
                children = cell.split()
                if min(c.min_side_m for c in children) >= source.min_cell_m:
                    store.add_cells(sid, children)
                    status = "split"
                    report.cells_split += 1
                else:
                    dense = source.dense_search(cell, budget)
                    if dense is not None:
                        places.extend(dense.places)
                        if dense.saturated:
                            note = "capped"
                    else:
                        note = "capped"
                    if note:
                        report.cells_capped += 1
            kept = _keep(area, places)
            new = sum(store.upsert_place(p, category.name) for p in kept)
            store.finish_cell(sid, cell, status, len(places), note)
            store.commit()
            report.cells_searched += 1
            report.places_seen += len(kept)
            report.places_new += new
            log(f"[{source.name}] block {report.cells_searched:>4} (level {cell.depth}) "
                f"{len(places):>3} results, {new:>3} new"
                f"{'  -> split into 4' if status == 'split' else ''}{'  (capped)' if note else ''}")
    except BudgetExhausted as exc:
        report.stopped_reason = str(exc)
    except KeyboardInterrupt:
        report.stopped_reason = "stopped with Ctrl+C (progress saved)"
    finally:
        store.commit()
        report.requests = budget.used_this_run - start_requests
    return report
