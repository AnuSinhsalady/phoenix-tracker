"""Google Places API (New): Nearby Search, with Text Search for very dense blocks.

Billing note: Google bills each request at the highest tier of any field asked for.
  basic -> Pro SKU        (5,000 free requests a month)
  full  -> Enterprise SKU (1,000 free requests a month): adds phone, website, rating, hours, price
"""
from __future__ import annotations

import time

import requests

from ..config import Category
from ..db import Budget
from ..geo import Cell
from ..models import BudgetExhausted, Place, SearchResult, SourceError, split_us_address, title_from_type
from .base import send

NEARBY_URL = "https://places.googleapis.com/v1/places:searchNearby"
TEXT_URL = "https://places.googleapis.com/v1/places:searchText"
MAX_PER_REQUEST = 20
TEXT_MAX_PAGES = 3          # Text Search returns at most 60 results across pages

BASIC_FIELDS = [
    "id", "displayName", "formattedAddress", "location", "types", "primaryType",
    "businessStatus", "googleMapsUri",
]
FULL_FIELDS = BASIC_FIELDS + [
    "nationalPhoneNumber", "websiteUri", "rating", "userRatingCount", "priceLevel",
    "regularOpeningHours",
]

PRICE_LEVELS = {
    "PRICE_LEVEL_FREE": "Free",
    "PRICE_LEVEL_INEXPENSIVE": "$",
    "PRICE_LEVEL_MODERATE": "$$",
    "PRICE_LEVEL_EXPENSIVE": "$$$",
    "PRICE_LEVEL_VERY_EXPENSIVE": "$$$$",
}


def field_mask(mode: str, with_page_token: bool = False) -> str:
    fields = FULL_FIELDS if mode == "full" else BASIC_FIELDS
    mask = ",".join(f"places.{f}" for f in fields)
    return mask + (",nextPageToken" if with_page_token else "")


def parse_place(item: dict) -> Place:
    loc = item.get("location") or {}
    street, city, state, zip_code = split_us_address(item.get("formattedAddress", ""))
    hours = item.get("regularOpeningHours") or {}
    return Place(
        source="google",
        source_id=item["id"],
        name=(item.get("displayName") or {}).get("text", ""),
        lat=float(loc.get("latitude", 0.0)),
        lng=float(loc.get("longitude", 0.0)),
        address=street,
        city=city,
        state=state,
        zip=zip_code,
        phone=item.get("nationalPhoneNumber", ""),
        website=item.get("websiteUri", ""),
        rating=item.get("rating"),
        rating_count=item.get("userRatingCount"),
        price_level=PRICE_LEVELS.get(item.get("priceLevel", ""), ""),
        cuisine=title_from_type(item.get("primaryType", "")),
        business_status=title_from_type((item.get("businessStatus") or "").lower()),
        hours="; ".join(hours.get("weekdayDescriptions", [])),
        maps_url=item.get("googleMapsUri", ""),
        raw=item,
    )


class GooglePlacesSource:
    name = "google"
    start_cell_m = 2000.0
    min_cell_m = 75.0       # small enough to separate restaurants inside one casino resort

    def __init__(self, api_key: str, category: Category, mode: str = "full",
                 session: requests.Session | None = None, pause_s: float = 0.1):
        if mode not in ("basic", "full"):
            raise ValueError("mode must be 'basic' or 'full'")
        self.api_key = api_key
        self.category = category
        self.mode = mode
        self.session = session or requests.Session()
        self.pause_s = pause_s
        tier = "enterprise" if mode == "full" else "pro"
        self.nearby_sku = f"google.nearby.{tier}"
        self.text_sku = f"google.text.{tier}"

    def _post(self, url: str, body: dict, mask: str) -> dict:
        resp = send(
            self.session, "POST", url, json=body,
            headers={
                "Content-Type": "application/json",
                "X-Goog-Api-Key": self.api_key,
                "X-Goog-FieldMask": mask,
            },
        )
        if self.pause_s:
            time.sleep(self.pause_s)
        if resp.status_code == 429:
            raise BudgetExhausted("Google returned 429 (quota exceeded or a quota cap you set was reached)")
        if resp.status_code != 200:
            raise SourceError(f"Google HTTP {resp.status_code}: {resp.text[:500]}")
        return resp.json()

    def search(self, cell: Cell, budget: Budget) -> SearchResult:
        budget.require(self.nearby_sku)
        lat, lng = cell.center
        body = {
            "includedTypes": [self.category.google_type],
            "maxResultCount": MAX_PER_REQUEST,
            "locationRestriction": {
                "circle": {"center": {"latitude": lat, "longitude": lng}, "radius": round(cell.radius_m(), 1)}
            },
        }
        data = self._post(NEARBY_URL, body, field_mask(self.mode))
        budget.record(self.nearby_sku)
        places = [parse_place(p) for p in data.get("places", []) if p.get("id")]
        return SearchResult(places, saturated=len(places) >= MAX_PER_REQUEST, requests=1)

    def dense_search(self, cell: Cell, budget: Budget) -> SearchResult:
        """Text Search over the cell's rectangle, paging up to 60 results."""
        budget.require(self.text_sku, TEXT_MAX_PAGES)
        body = {
            "textQuery": self.category.query,
            "includedType": self.category.google_type,
            "strictTypeFiltering": True,
            "pageSize": MAX_PER_REQUEST,
            "locationRestriction": {
                "rectangle": {
                    "low": {"latitude": cell.south, "longitude": cell.west},
                    "high": {"latitude": cell.north, "longitude": cell.east},
                }
            },
        }
        places: list[Place] = []
        token = None
        pages = 0
        while pages < TEXT_MAX_PAGES:
            if token:
                body["pageToken"] = token
            data = self._post(TEXT_URL, body, field_mask(self.mode, with_page_token=True))
            budget.record(self.text_sku)
            pages += 1
            places.extend(parse_place(p) for p in data.get("places", []) if p.get("id"))
            token = data.get("nextPageToken")
            if not token:
                break
        return SearchResult(places, saturated=bool(token) or len(places) >= MAX_PER_REQUEST * TEXT_MAX_PAGES,
                            requests=pages)
