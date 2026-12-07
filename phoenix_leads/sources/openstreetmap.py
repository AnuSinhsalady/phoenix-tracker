"""OpenStreetMap via the Overpass API: free, no key, no account, no card.

The data is open (ODbL licence): it may be stored and reused, with the credit
"(c) OpenStreetMap contributors". Coverage depends on volunteers, so some
restaurants are missing and phone numbers are often blank.
Overpass returns everything in an area in one query, so blocks are large and never split.
Please keep usage polite (the public server asks for well under 10,000 queries a day).
"""
from __future__ import annotations

import time

import requests

from ..config import Category
from ..db import Budget
from ..geo import Cell
from ..models import Place, SearchResult, SourceError
from .base import send

# The main public server, then public mirrors to fall back on when it is busy.
OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
USER_AGENT = "phoenix-leads/0.1 (restaurant lead research; python-requests)"
SKU = "osm.calls"


def build_query(cell: Cell, tags: tuple[tuple[str, str], ...], timeout_s: int = 90) -> str:
    bbox = f"{cell.south:.6f},{cell.west:.6f},{cell.north:.6f},{cell.east:.6f}"
    parts = []
    for key, value in tags:
        for kind in ("node", "way"):
            parts.append(f'  {kind}["{key}"="{value}"]["name"]({bbox});')
    body = "\n".join(parts)
    return f"[out:json][timeout:{timeout_s}];\n(\n{body}\n);\nout center tags;"


def _cuisine(tags: dict) -> str:
    raw = tags.get("cuisine", "")
    if raw:
        return ", ".join(c.strip().replace("_", " ").title() for c in raw.split(";") if c.strip())
    return "Fast Food" if tags.get("amenity") == "fast_food" else ""


def parse_element(el: dict) -> Place | None:
    tags = el.get("tags") or {}
    name = tags.get("name", "").strip()
    if not name:
        return None
    if "lat" in el:
        lat, lng = el["lat"], el["lon"]
    elif el.get("center"):
        lat, lng = el["center"]["lat"], el["center"]["lon"]
    else:
        return None
    street = " ".join(p for p in (tags.get("addr:housenumber", ""), tags.get("addr:street", "")) if p)
    unit = tags.get("addr:unit")
    if street and unit:
        street += f" #{unit}"
    kind, osm_id = el["type"], el["id"]
    return Place(
        source="osm",
        source_id=f"{kind}/{osm_id}",
        name=name,
        lat=float(lat),
        lng=float(lng),
        address=street,
        city=tags.get("addr:city", ""),
        state=tags.get("addr:state", ""),
        zip=tags.get("addr:postcode", ""),
        phone=tags.get("phone") or tags.get("contact:phone", ""),
        website=tags.get("website") or tags.get("contact:website", ""),
        cuisine=_cuisine(tags),
        hours=tags.get("opening_hours", ""),
        maps_url=f"https://www.openstreetmap.org/{kind}/{osm_id}",
        raw=el,
    )


class OpenStreetMapSource:
    name = "osm"
    start_cell_m = 8000.0
    min_cell_m = 8000.0

    def __init__(self, category: Category, session: requests.Session | None = None, pause_s: float = 2.0,
                 retry_wait_s: float = 30.0):
        if not category.osm_tags:
            raise ValueError(f"category {category.name} has no OpenStreetMap tags")
        self.category = category
        self.session = session or requests.Session()
        self.pause_s = pause_s
        self.retry_wait_s = retry_wait_s

    def search(self, cell: Cell, budget: Budget) -> SearchResult:
        budget.require(SKU)
        query = build_query(cell, self.category.osm_tags)
        errors = []
        for round_no in range(2):                    # two passes over all servers
            for url in OVERPASS_URLS:
                try:
                    resp = send(self.session, "POST", url, data={"data": query},
                                headers={"User-Agent": USER_AGENT}, tries=2)
                except SourceError as exc:           # busy or unreachable: try the next server
                    errors.append(f"{url.split('/')[2]}: {str(exc)[:80]}")
                    continue
                budget.record(SKU)
                if resp.status_code == 200:
                    try:
                        data = resp.json()           # some mirrors answer 200 with an HTML error page
                    except ValueError:
                        errors.append(f"{url.split('/')[2]}: answered with a web page, not data")
                        continue
                    if self.pause_s:
                        time.sleep(self.pause_s)
                    break
                errors.append(f"{url.split('/')[2]}: HTTP {resp.status_code}")
            else:
                if round_no == 0:
                    time.sleep(self.retry_wait_s)    # every server busy: wait, then one more pass
                continue
            break
        else:
            raise SourceError("all OpenStreetMap servers are busy right now; try again in a few minutes. "
                              + "; ".join(errors[-3:]))
        places = [p for p in (parse_element(e) for e in data.get("elements", [])) if p]
        return SearchResult(places, saturated=False)

    def dense_search(self, cell: Cell, budget: Budget) -> None:
        return None
