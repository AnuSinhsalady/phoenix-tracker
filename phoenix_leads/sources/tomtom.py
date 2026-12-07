"""TomTom Search API, category search: free 2,500 requests a month, no card.

Up to 100 places per request, paged with `ofs`. Results usually include phone and website.
TomTom calls its free tier an evaluation: check their terms before relying on it commercially.
"""
from __future__ import annotations

import time
from urllib.parse import quote

import requests

from ..config import Category
from ..db import Budget
from ..geo import Cell
from ..models import BudgetExhausted, Place, SearchResult, SourceError
from .base import send

URL = "https://api.tomtom.com/search/2/categorySearch/{query}.json"
SKU = "tomtom.search"
PAGE_SIZE = 100
MAX_PAGES = 3               # 300 places per block before the block is split


def _hours(poi: dict) -> str:
    ranges = (poi.get("openingHours") or {}).get("timeRanges") or []
    out = []
    for r in ranges[:7]:
        s, e = r.get("startTime") or {}, r.get("endTime") or {}
        if s and e:
            out.append(f"{s.get('date', '')} {s.get('hour', 0):02d}:{s.get('minute', 0):02d}-"
                       f"{e.get('hour', 0):02d}:{e.get('minute', 0):02d}")
    return "; ".join(out)


def _cuisine(poi: dict) -> str:
    for c in poi.get("classifications") or []:
        names = c.get("names") or []
        name = next((n.get("name") for n in names if n.get("nameLocale", "en-US").startswith("en")), None)
        if name and name.lower() != "restaurant":
            return name.title()
    return ""


def parse_result(item: dict) -> Place | None:
    poi = item.get("poi") or {}
    name = (poi.get("name") or "").strip()
    pos = item.get("position") or {}
    if not name or "lat" not in pos or not item.get("id"):
        return None
    addr = item.get("address") or {}
    street = " ".join(p for p in (addr.get("streetNumber", ""), addr.get("streetName", "")) if p)
    url = poi.get("url", "")
    if url and not url.startswith("http"):
        url = "http://" + url
    return Place(
        source="tomtom",
        source_id=item["id"],
        name=name,
        lat=float(pos["lat"]),
        lng=float(pos["lon"]),
        address=street or addr.get("freeformAddress", ""),
        city=addr.get("municipality", ""),
        state=addr.get("countrySubdivisionCode") or addr.get("countrySubdivision", ""),
        zip=addr.get("postalCode", ""),
        phone=poi.get("phone", ""),
        website=url,
        cuisine=_cuisine(poi),
        hours=_hours(poi),
        raw=item,
    )


class TomTomSource:
    name = "tomtom"
    start_cell_m = 4000.0
    min_cell_m = 150.0

    def __init__(self, api_key: str, category: Category, session: requests.Session | None = None,
                 pause_s: float = 0.25):
        if not category.tomtom_category_ids:
            raise ValueError(f"category {category.name} has no TomTom category IDs")
        self.api_key = api_key
        self.category = category
        self.session = session or requests.Session()
        self.pause_s = pause_s

    def search(self, cell: Cell, budget: Budget) -> SearchResult:
        places: list[Place] = []
        ofs, pages, total = 0, 0, 0
        url = URL.format(query=quote(self.category.query))
        while pages < MAX_PAGES:
            budget.require(SKU)
            params = {
                "key": self.api_key,
                "categorySet": ",".join(self.category.tomtom_category_ids),
                "topLeft": f"{cell.north:.6f},{cell.west:.6f}",
                "btmRight": f"{cell.south:.6f},{cell.east:.6f}",
                "countrySet": "US",
                "language": "en-US",
                "limit": PAGE_SIZE,
                "ofs": ofs,
            }
            resp = send(self.session, "GET", url, params=params)
            budget.record(SKU)
            if self.pause_s:
                time.sleep(self.pause_s)
            if resp.status_code == 429:
                raise BudgetExhausted("TomTom returned 429 (too many requests)")
            if resp.status_code == 403:
                raise SourceError(f"TomTom 403 (key invalid, not enabled for Search API, or monthly limit reached): "
                                  f"{resp.text[:200]}")
            if resp.status_code != 200:
                raise SourceError(f"TomTom HTTP {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
            results = data.get("results") or []
            total = (data.get("summary") or {}).get("totalResults", len(results))
            pages += 1
            places.extend(p for p in (parse_result(r) for r in results) if p)
            ofs += len(results)
            if len(results) < PAGE_SIZE or ofs >= total:
                break
        return SearchResult(places, saturated=ofs < total, requests=pages)

    def dense_search(self, cell: Cell, budget: Budget) -> None:
        return None
