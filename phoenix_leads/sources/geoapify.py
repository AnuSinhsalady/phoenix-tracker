"""Geoapify Places API: free plan 3,000 credits a day, no card, business use and storage allowed.

Billing: 1 credit per 20 places returned (a full page of 500 places costs 25 credits).
Geoapify's data comes from OpenStreetMap. The documented result fields are name and
address; phone, website and hours are read from the extra fields Geoapify includes when
present (contact, website, opening_hours, datasource.raw).
Attribution required: "Powered by Geoapify" and "(c) OpenStreetMap contributors".
"""
from __future__ import annotations

import math
import time

import requests

from ..config import Category
from ..db import Budget
from ..geo import Cell
from ..models import BudgetExhausted, Place, SearchResult, SourceError
from .base import send

PLACES_URL = "https://api.geoapify.com/v2/places"
SKU = "geoapify.credits"
PAGE_SIZE = 500
MAX_PAGES = 4               # 2,000 places per block before the block is split


def credits_for(results: int) -> int:
    return max(1, math.ceil(results / 20))


def _cuisine(props: dict, raw: dict) -> str:
    value = raw.get("cuisine") or (props.get("catering") or {}).get("cuisine", "")
    if value:
        return ", ".join(c.strip().replace("_", " ").title() for c in str(value).split(";") if c.strip())
    cats = props.get("categories") or []
    return "Fast Food" if "catering.fast_food" in cats else ""


def parse_feature(feature: dict) -> Place | None:
    props = feature.get("properties") or {}
    name = (props.get("name") or "").strip()
    if not name or "place_id" not in props:
        return None
    raw = (props.get("datasource") or {}).get("raw") or {}
    contact = props.get("contact") or {}
    street = props.get("address_line1", "")
    if street == name:   # address_line1 is the name when the place has a name; build the street instead
        street = " ".join(p for p in (props.get("housenumber", ""), props.get("street", "")) if p)
    return Place(
        source="geoapify",
        source_id=props["place_id"],
        name=name,
        lat=float(props["lat"]),
        lng=float(props["lon"]),
        address=street,
        city=props.get("city", ""),
        state=props.get("state_code") or props.get("state", ""),
        zip=props.get("postcode", ""),
        phone=contact.get("phone") or raw.get("phone") or raw.get("contact:phone", ""),
        website=props.get("website") or raw.get("website") or raw.get("contact:website", ""),
        cuisine=_cuisine(props, raw),
        hours=props.get("opening_hours") or raw.get("opening_hours", ""),
        raw=props,
    )


class GeoapifySource:
    name = "geoapify"
    start_cell_m = 4000.0
    min_cell_m = 250.0

    def __init__(self, api_key: str, category: Category, session: requests.Session | None = None,
                 pause_s: float = 0.25):
        if not category.geoapify_categories:
            raise ValueError(f"category {category.name} has no Geoapify categories")
        self.api_key = api_key
        self.category = category
        self.session = session or requests.Session()
        self.pause_s = pause_s

    def search(self, cell: Cell, budget: Budget) -> SearchResult:
        places: list[Place] = []
        offset, pages, last_count = 0, 0, 0
        while pages < MAX_PAGES:
            budget.require(SKU, credits_for(PAGE_SIZE), requests=1)
            params = {
                "categories": ",".join(self.category.geoapify_categories),
                "filter": f"rect:{cell.west:.6f},{cell.south:.6f},{cell.east:.6f},{cell.north:.6f}",
                "limit": PAGE_SIZE,
                "offset": offset,
                "lang": "en",
                "apiKey": self.api_key,
            }
            resp = send(self.session, "GET", PLACES_URL, params=params)
            if self.pause_s:
                time.sleep(self.pause_s)
            if resp.status_code == 429:
                raise BudgetExhausted("Geoapify returned 429 (daily credits or rate limit reached)")
            if resp.status_code != 200:
                raise SourceError(f"Geoapify HTTP {resp.status_code}: {resp.text[:300]}")
            features = resp.json().get("features", [])
            budget.record(SKU, credits_for(len(features)), requests=1)
            pages += 1
            last_count = len(features)
            places.extend(p for p in (parse_feature(f) for f in features) if p)
            if last_count < PAGE_SIZE:
                break
            offset += PAGE_SIZE
        return SearchResult(places, saturated=pages >= MAX_PAGES and last_count >= PAGE_SIZE, requests=pages)

    def dense_search(self, cell: Cell, budget: Budget) -> None:
        return None
