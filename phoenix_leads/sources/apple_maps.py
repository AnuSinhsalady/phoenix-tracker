"""Apple Maps Server API search.

Apple returns name, address, coordinates and category, but no phone number or
website. It adds coverage, and the merge step pairs Apple results with Google ones.
Free allowance: 25,000 calls per day (shared with MapKit JS).
Needs an Apple Developer account with a Maps ID and a private key (.p8).
"""
from __future__ import annotations

import hashlib
import time
from pathlib import Path
from urllib.parse import quote

import jwt
import requests

from ..config import Category
from ..db import Budget
from ..geo import Cell
from ..models import BudgetExhausted, Place, SearchResult, SourceError, title_from_type
from .base import send

API = "https://maps-api.apple.com/v1"
SKU = "apple.calls"


def make_auth_token(team_id: str, key_id: str, private_key: str, lifetime_s: int = 3600,
                    now: int | None = None) -> str:
    """Signed JWT ("Maps auth token") that is exchanged for a short-lived access token."""
    iat = int(now if now is not None else time.time())
    return jwt.encode(
        {"iss": team_id, "iat": iat, "exp": iat + lifetime_s, "scope": "server_api"},
        private_key,
        algorithm="ES256",
        headers={"kid": key_id, "typ": "JWT"},
    )


def apple_maps_link(name: str, lat: float, lng: float) -> str:
    return f"https://maps.apple.com/?q={quote(name)}&ll={lat:.6f},{lng:.6f}"


def parse_place(item: dict) -> Place:
    coord = item.get("coordinate") or {}
    lat = float(coord.get("latitude", 0.0))
    lng = float(coord.get("longitude", 0.0))
    name = item.get("name", "")
    sa = item.get("structuredAddress") or {}
    lines = item.get("formattedAddressLines") or []
    street = sa.get("fullThoroughfare") or (lines[0] if lines else "")
    place_id = item.get("id")
    if not place_id:
        # Older responses can lack an id: derive a stable one from name + position.
        place_id = "noid-" + hashlib.sha1(f"{name}|{lat:.5f}|{lng:.5f}".encode()).hexdigest()[:16]
    return Place(
        source="apple",
        source_id=place_id,
        name=name,
        lat=lat,
        lng=lng,
        address=street,
        city=sa.get("locality", ""),
        state=sa.get("administrativeAreaCode") or sa.get("administrativeArea", ""),
        zip=sa.get("postCode", ""),
        cuisine=title_from_type(item.get("poiCategory", "")),
        maps_url=apple_maps_link(name, lat, lng),
        raw=item,
    )


class AppleMapsSource:
    name = "apple"
    start_cell_m = 1000.0
    min_cell_m = 75.0

    def __init__(self, team_id: str, key_id: str, private_key_path: Path, category: Category,
                 session: requests.Session | None = None, max_pages: int = 5, pause_s: float = 0.1):
        self.team_id = team_id
        self.key_id = key_id
        self.private_key = Path(private_key_path).read_text(encoding="utf-8")
        self.category = category
        self.session = session or requests.Session()
        self.max_pages = max_pages
        self.pause_s = pause_s
        self._access_token: str | None = None
        self._token_expires = 0.0

    # ---- auth ----------------------------------------------------------
    def _token(self, budget: Budget, force: bool = False) -> str:
        if not force and self._access_token and time.time() < self._token_expires - 60:
            return self._access_token
        budget.require(SKU)
        auth = make_auth_token(self.team_id, self.key_id, self.private_key)
        resp = send(self.session, "GET", f"{API}/token", headers={"Authorization": f"Bearer {auth}"})
        budget.record(SKU)
        if resp.status_code == 429:
            raise BudgetExhausted("Apple returned 429 (daily quota reached)")
        if resp.status_code != 200:
            raise SourceError(f"Apple token HTTP {resp.status_code}: {resp.text[:500]} "
                              "(check APPLE_TEAM_ID, APPLE_KEY_ID and the .p8 key)")
        data = resp.json()
        self._access_token = data["accessToken"]
        self._token_expires = time.time() + float(data.get("expiresInSeconds", 1800))
        return self._access_token

    def _get(self, path: str, params: dict, budget: Budget) -> dict:
        budget.require(SKU)
        for attempt in range(2):
            token = self._token(budget, force=attempt > 0)
            resp = send(self.session, "GET", f"{API}{path}", params=params,
                        headers={"Authorization": f"Bearer {token}"})
            budget.record(SKU)
            if resp.status_code == 401 and attempt == 0:
                continue  # token expired early: refresh once
            break
        if self.pause_s:
            time.sleep(self.pause_s)
        if resp.status_code == 429:
            raise BudgetExhausted("Apple returned 429 (daily quota reached)")
        if resp.status_code != 200:
            raise SourceError(f"Apple HTTP {resp.status_code}: {resp.text[:500]}")
        return resp.json()

    # ---- search --------------------------------------------------------
    def search(self, cell: Cell, budget: Budget) -> SearchResult:
        params = {
            "q": self.category.query,
            "includePoiCategories": self.category.apple_poi,
            "resultTypeFilter": "Poi",
            # Apple's format: north-lat,east-lon,south-lat,west-lon
            "searchRegion": f"{cell.north:.6f},{cell.east:.6f},{cell.south:.6f},{cell.west:.6f}",
            "searchRegionPriority": "required",
            "limitToCountries": "US",
            "lang": "en-US",
            "enablePagination": "true",
        }
        places: list[Place] = []
        pages = 0
        token = None
        while pages < self.max_pages:
            if token:
                params["pageToken"] = token
            data = self._get("/search", params, budget)
            pages += 1
            places.extend(parse_place(p) for p in data.get("results") or [])
            token = (data.get("paginationInfo") or {}).get("nextPageToken")
            if not token:
                break
        return SearchResult(places, saturated=bool(token), requests=pages)

    def dense_search(self, cell: Cell, budget: Budget) -> SearchResult | None:
        return None
