"""Settings: areas, business categories, free-tier limits and credentials."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DEFAULT_DB = ROOT / "data" / "leads.db"
DEMO_DB = ROOT / "data" / "demo.db"
DEFAULT_CSV = ROOT / "out" / "leads.csv"


@dataclass(frozen=True)
class Area:
    """A rectangle to sweep. Coordinates are decimal degrees."""

    name: str
    label: str
    south: float
    west: float
    north: float
    east: float


# Bounding boxes are approximate rectangles, not exact city limits.
# Add more areas here (other cities, the whole state) as the project grows.
AREAS: dict[str, Area] = {
    "strip-downtown": Area(
        "strip-downtown",
        "Las Vegas Strip + Downtown (small, dense test area)",
        south=36.080, west=-115.200, north=36.180, east=-115.130,
    ),
    "las-vegas-city": Area(
        "las-vegas-city",
        "City of Las Vegas (approximate box, includes some edges of neighbours)",
        south=36.130, west=-115.420, north=36.340, east=-115.060,
    ),
    "las-vegas-valley": Area(
        "las-vegas-valley",
        "Las Vegas Valley: Las Vegas, the Strip, Henderson, North Las Vegas, Summerlin",
        south=35.950, west=-115.400, north=36.330, east=-114.920,
    ),
}


@dataclass(frozen=True)
class Category:
    """How one kind of business is named in each source."""

    name: str
    google_type: str      # Google Places "includedTypes" value
    apple_poi: str        # Apple Maps "includePoiCategories" value
    query: str            # free-text query word used by text searches
    osm_tags: tuple[tuple[str, str], ...] = ()   # OpenStreetMap key=value tags
    geoapify_categories: tuple[str, ...] = ()    # Geoapify category strings
    tomtom_category_ids: tuple[str, ...] = ()    # TomTom categorySet IDs


# Restaurants only for now. To expand, add e.g. bars, cafes, salons here.
CATEGORIES: dict[str, Category] = {
    "restaurants": Category(
        "restaurants", google_type="restaurant", apple_poi="Restaurant", query="restaurant",
        osm_tags=(("amenity", "restaurant"), ("amenity", "fast_food")),
        geoapify_categories=("catering.restaurant", "catering.fast_food"),
        tomtom_category_ids=("7315",),   # 7315 = Restaurant (includes fast food)
    ),
}


# First three digits of valid ZIP codes per state. Records whose ZIP doesn't fit their state
# are data errors (e.g. a Miami restaurant placed in Las Vegas) and are left out of exports.
STATE_ZIP_PREFIXES: dict[str, tuple[str, ...]] = {
    "NV": ("889", "890", "891", "893", "894", "895", "897", "898"),
}


@dataclass(frozen=True)
class SkuLimit:
    period: str     # "month" or "day": when the free allowance resets
    free: int       # free billable calls per period (published by the provider)
    guard: int      # where this tool stops by default, a little under `free`


# Free allowances as published in December 2026:
#  Google Places API (New): Pro 5,000/month, Enterprise 1,000/month, per SKU.
#  Apple Maps Server API: 25,000 calls/day shared with MapKit JS.
#  Geoapify: 3,000 credits/day (no card). TomTom Search API: 2,500 requests/month (no card).
# The tool counts its own calls only. Calls made with the same keys elsewhere
# are not seen, so also set a quota cap in Google Cloud (see README).
SKU_LIMITS: dict[str, SkuLimit] = {
    "google.nearby.pro": SkuLimit("month", 5000, 4900),
    "google.nearby.enterprise": SkuLimit("month", 1000, 950),
    "google.text.pro": SkuLimit("month", 5000, 4900),
    "google.text.enterprise": SkuLimit("month", 1000, 950),
    "apple.calls": SkuLimit("day", 25000, 24000),
    "geoapify.credits": SkuLimit("day", 3000, 2800),     # 1 credit per 20 places returned
    "tomtom.search": SkuLimit("month", 2500, 2400),
}


def env(name: str) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or None


def resolve_path(value: str | None) -> Path | None:
    if not value:
        return None
    path = Path(value)
    return path if path.is_absolute() else ROOT / path
