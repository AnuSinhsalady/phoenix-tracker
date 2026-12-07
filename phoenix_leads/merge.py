"""Pairs Google and Apple results for the same restaurant into one lead."""
from __future__ import annotations

import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

from .geo import haversine_m

STOP_WORDS = {"the", "restaurant", "restaurants", "and", "las", "vegas", "lv", "nv"}
BUCKET = 500  # ~220 m lat buckets for the neighbour lookup


def normalize_name(name: str) -> str:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    text = text.replace("&", " and ").replace("'", "")
    tokens = re.findall(r"[a-z0-9]+", text)
    kept = [t for t in tokens if t not in STOP_WORDS]
    return " ".join(kept or tokens)


def name_score(a: str, b: str) -> float:
    na, nb = normalize_name(a), normalize_name(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ta, tb = set(na.split()), set(nb.split())
    if ta and tb and (ta <= tb or tb <= ta):
        return 0.9
    jaccard = len(ta & tb) / len(ta | tb)
    return max(SequenceMatcher(None, na, nb).ratio(), jaccard)


def is_same_place(name_a: str, lat_a: float, lng_a: float,
                  name_b: str, lat_b: float, lng_b: float) -> float:
    """Match score in 0..1 (0 means not the same place)."""
    dist = haversine_m(lat_a, lng_a, lat_b, lng_b)
    if dist > 120:
        return 0.0
    score = name_score(name_a, name_b)
    if score >= 0.8 or (dist <= 30 and score >= 0.6):
        return score - dist / 10_000  # prefer the closer candidate on ties
    return 0.0


@dataclass
class Lead:
    name: str
    cuisine: str
    phone: str
    website: str
    address: str
    city: str
    state: str
    zip: str
    rating: float | None
    rating_count: int | None
    price_level: str
    business_status: str
    hours: str
    google_maps_url: str
    apple_maps_url: str
    found_on: str
    google_place_id: str
    apple_place_id: str
    first_seen: str
    last_updated: str


def build_leads(rows: list[sqlite3.Row], include_closed: bool = False) -> list[Lead]:
    """Turn stored places into one lead per restaurant, Google and Apple combined."""
    google = [r for r in rows if r["source"] in ("google", "mock")]
    apple = [r for r in rows if r["source"] == "apple"]

    buckets: dict[tuple[int, int], list[int]] = {}
    for i, g in enumerate(google):
        buckets.setdefault((round(g["lat"] * BUCKET), round(g["lng"] * BUCKET)), []).append(i)

    matched_google: dict[int, sqlite3.Row] = {}
    apple_only: list[sqlite3.Row] = []
    for a in apple:
        by, bx = round(a["lat"] * BUCKET), round(a["lng"] * BUCKET)
        best, best_score = None, 0.0
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for i in buckets.get((by + dy, bx + dx), []):
                    if i in matched_google:
                        continue
                    g = google[i]
                    s = is_same_place(a["name"], a["lat"], a["lng"], g["name"], g["lat"], g["lng"])
                    if s > best_score:
                        best, best_score = i, s
        if best is None:
            apple_only.append(a)
        else:
            matched_google[best] = a

    leads: list[Lead] = []
    for i, g in enumerate(google):
        a = matched_google.get(i)
        leads.append(_lead(g, a))
    for a in apple_only:
        leads.append(_lead(None, a))

    if not include_closed:
        leads = [l for l in leads if l.business_status.lower() != "closed permanently"]
    leads.sort(key=lambda l: (l.zip, l.name.lower()))
    return leads


def _lead(g: sqlite3.Row | None, a: sqlite3.Row | None) -> Lead:
    src = g if g is not None else a
    found = "Google + Apple" if g is not None and a is not None else ("Apple" if g is None else "Google")
    if g is not None and g["source"] == "mock":
        found = "SAMPLE"
    first_seen = min(r["first_seen"] for r in (g, a) if r is not None)
    last_seen = max(r["last_seen"] for r in (g, a) if r is not None)
    return Lead(
        name=src["name"] or "",
        cuisine=src["cuisine"] or "",
        phone=(g["phone"] if g is not None else "") or "",
        website=(g["website"] if g is not None else "") or "",
        address=src["address"] or (a["address"] if a is not None else "") or "",
        city=src["city"] or (a["city"] if a is not None else "") or "",
        state=src["state"] or (a["state"] if a is not None else "") or "",
        zip=src["zip"] or (a["zip"] if a is not None else "") or "",
        rating=g["rating"] if g is not None else None,
        rating_count=g["rating_count"] if g is not None else None,
        price_level=(g["price_level"] if g is not None else "") or "",
        business_status=(g["business_status"] if g is not None else "") or "",
        hours=(g["hours"] if g is not None else "") or "",
        google_maps_url=(g["maps_url"] if g is not None else "") or "",
        apple_maps_url=(a["maps_url"] if a is not None else "") or "",
        found_on=found,
        google_place_id=g["source_id"] if g is not None else "",
        apple_place_id=a["source_id"] if a is not None else "",
        first_seen=first_seen[:10],
        last_updated=last_seen[:10],
    )
