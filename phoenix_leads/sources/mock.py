"""Offline stand-in source with made-up places, for trying the pipeline without API keys.

Every name starts with "SAMPLE" so mock rows can never be mistaken for real leads.
It mimics Google's 20-results-per-request cap so the block splitting gets exercised.
"""
from __future__ import annotations

import random

from ..config import Area
from ..db import Budget
from ..geo import Cell
from ..models import Place, SearchResult

CUISINES = ["Mexican Restaurant", "Pizza Restaurant", "Sushi Restaurant", "Steak House",
            "Thai Restaurant", "Fast Food Restaurant", "Breakfast Restaurant", "Chinese Restaurant"]


class MockSource:
    name = "mock"
    start_cell_m = 2000.0
    min_cell_m = 75.0
    cap = 20

    def __init__(self, area: Area, count: int = 400, seed: int = 7, dense_spots: int = 3,
                 spread_deg: float = 0.0004):
        rng = random.Random(seed)
        self.places: list[Place] = []
        hotspots = [(rng.uniform(area.south, area.north), rng.uniform(area.west, area.east))
                    for _ in range(dense_spots)]
        for i in range(count):
            if i % 3 == 0 and hotspots:   # a third of places cluster tightly, like casinos on the Strip
                hlat, hlng = hotspots[(i // 3) % len(hotspots)]
                lat, lng = hlat + rng.gauss(0, spread_deg), hlng + rng.gauss(0, spread_deg)
            else:
                lat, lng = rng.uniform(area.south, area.north), rng.uniform(area.west, area.east)
            n = i + 1
            self.places.append(Place(
                source="mock", source_id=f"mock-{n:05d}", name=f"SAMPLE Diner {n:04d}",
                lat=lat, lng=lng, address=f"{100 + n} Sample St", city="Las Vegas", state="NV",
                zip="89101", phone=f"(702) 555-{n % 10000:04d}", website="",
                rating=round(rng.uniform(3.0, 5.0), 1), rating_count=rng.randint(5, 3000),
                price_level=rng.choice(["$", "$$", "$$$"]), cuisine=rng.choice(CUISINES),
                business_status="Operational",
            ))

    def _in(self, cell: Cell) -> list[Place]:
        return [p for p in self.places if cell.contains(p.lat, p.lng)]

    def search(self, cell: Cell, budget: Budget) -> SearchResult:
        budget.require("mock.calls")
        budget.record("mock.calls")
        found = self._in(cell)
        return SearchResult(found[: self.cap], saturated=len(found) >= self.cap)

    def dense_search(self, cell: Cell, budget: Budget) -> SearchResult:
        budget.require("mock.calls", 3)
        budget.record("mock.calls", 3)
        found = self._in(cell)
        return SearchResult(found[:60], saturated=len(found) > 60, requests=3)
