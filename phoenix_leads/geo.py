"""Grid cells used to sweep an area block by block."""
from __future__ import annotations

import math
from dataclasses import dataclass

from .config import Area

EARTH_RADIUS_M = 6_371_000.0
M_PER_DEG_LAT = 111_320.0


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


@dataclass(frozen=True)
class Cell:
    south: float
    west: float
    north: float
    east: float
    depth: int = 0

    @property
    def key(self) -> str:
        return f"{self.south:.6f},{self.west:.6f},{self.north:.6f},{self.east:.6f}"

    @property
    def center(self) -> tuple[float, float]:
        return (self.south + self.north) / 2, (self.west + self.east) / 2

    @property
    def height_m(self) -> float:
        return (self.north - self.south) * M_PER_DEG_LAT

    @property
    def width_m(self) -> float:
        lat = self.center[0]
        return (self.east - self.west) * M_PER_DEG_LAT * math.cos(math.radians(lat))

    @property
    def min_side_m(self) -> float:
        return min(self.width_m, self.height_m)

    def radius_m(self) -> float:
        """Radius of the smallest circle around the centre that covers the whole cell."""
        lat, lng = self.center
        return haversine_m(lat, lng, self.north, self.east)

    def contains(self, lat: float, lng: float) -> bool:
        return self.south <= lat <= self.north and self.west <= lng <= self.east

    def split(self) -> list["Cell"]:
        mid_lat, mid_lng = self.center
        d = self.depth + 1
        return [
            Cell(self.south, self.west, mid_lat, mid_lng, d),
            Cell(self.south, mid_lng, mid_lat, self.east, d),
            Cell(mid_lat, self.west, self.north, mid_lng, d),
            Cell(mid_lat, mid_lng, self.north, self.east, d),
        ]


def area_cell(area: Area) -> Cell:
    return Cell(area.south, area.west, area.north, area.east)


def grid(area: Area, cell_m: float) -> list[Cell]:
    """Split an area into roughly square cells about `cell_m` metres on a side."""
    mid_lat = (area.south + area.north) / 2
    dlat = cell_m / M_PER_DEG_LAT
    dlng = cell_m / (M_PER_DEG_LAT * math.cos(math.radians(mid_lat)))
    rows = max(1, math.ceil((area.north - area.south) / dlat))
    cols = max(1, math.ceil((area.east - area.west) / dlng))
    step_lat = (area.north - area.south) / rows
    step_lng = (area.east - area.west) / cols
    cells = []
    for r in range(rows):
        for c in range(cols):
            s = area.south + r * step_lat
            w = area.west + c * step_lng
            n = area.north if r == rows - 1 else s + step_lat
            e = area.east if c == cols - 1 else w + step_lng
            cells.append(Cell(s, w, n, e, 0))
    return cells
