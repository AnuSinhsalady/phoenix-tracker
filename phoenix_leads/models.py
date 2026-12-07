"""Shared data types."""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class Place:
    """One business as one source reports it."""

    source: str                 # "google", "apple" or "mock"
    source_id: str              # the source's own place ID
    name: str
    lat: float
    lng: float
    address: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""
    phone: str = ""
    website: str = ""
    rating: float | None = None
    rating_count: int | None = None
    price_level: str = ""
    cuisine: str = ""
    business_status: str = ""
    hours: str = ""
    maps_url: str = ""
    raw: dict = field(default_factory=dict)


@dataclass
class SearchResult:
    places: list[Place]
    saturated: bool             # True when the source hit its result cap, so the cell needs splitting
    requests: int = 1


class BudgetExhausted(Exception):
    """Raised before a request that would go past the free-tier guard or the run limit."""


class SourceError(Exception):
    """A source returned an error the scan cannot continue past (bad key, API not enabled...)."""


_US_TAIL = re.compile(r",\s*([^,]+),\s*([A-Z]{2})\s+(\d{5})(?:-\d{4})?(?:,\s*(?:USA|United States))?\s*$")


def split_us_address(formatted: str) -> tuple[str, str, str, str]:
    """'3570 S Las Vegas Blvd, Las Vegas, NV 89109, USA' -> (street, city, state, zip)."""
    if not formatted:
        return "", "", "", ""
    m = _US_TAIL.search(formatted)
    if not m:
        return formatted, "", "", ""
    street = formatted[: m.start()].strip(" ,")
    return street, m.group(1).strip(), m.group(2), m.group(3)


def title_from_type(value: str) -> str:
    """'mexican_restaurant' -> 'Mexican Restaurant'."""
    return value.replace("_", " ").title() if value else ""
