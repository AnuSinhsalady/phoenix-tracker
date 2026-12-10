"""Combines results from all sources (Google, TomTom, Geoapify, Apple, OpenStreetMap) for the same restaurant into one lead.

Google results are the base. Apple and OpenStreetMap results are matched to them (and to
each other) when they are within about 100 m and the names match; anything unmatched
becomes its own lead. Google's data wins when sources disagree; OpenStreetMap fills in
phone, website, hours and cuisine when Google has none.
"""
from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from .config import STATE_ZIP_PREFIXES
from .geo import haversine_m

STOP_WORDS = {"the", "restaurant", "restaurants", "and", "las", "vegas", "lv", "nv"}
BUCKET = 500  # ~220 m lat buckets for the neighbour lookup
SOURCE_LABELS = {"google": "Google", "tomtom": "TomTom", "geoapify": "Geoapify", "apple": "Apple",
                 "osm": "OpenStreetMap"}
LABEL_ORDER = ["google", "tomtom", "geoapify", "apple", "osm"]
SECONDARY = ["tomtom", "geoapify", "apple", "osm"]   # matched onto the Google base, in this order
ANCHOR_ORDER = ["google", "mock", "tomtom", "geoapify", "apple", "osm"]
# Field priority when sources disagree (first non-empty wins).
PRIORITY = {
    "name": ["google", "mock", "tomtom", "geoapify", "apple", "osm"],
    "address": ["google", "mock", "tomtom", "geoapify", "apple", "osm"],
    "city": ["google", "mock", "tomtom", "geoapify", "apple", "osm"],
    "state": ["google", "mock", "tomtom", "geoapify", "apple", "osm"],
    "zip": ["google", "mock", "tomtom", "geoapify", "apple", "osm"],
    "phone": ["google", "mock", "tomtom", "geoapify", "osm"],
    "website": ["google", "mock", "tomtom", "geoapify", "osm"],
    "cuisine": ["google", "mock", "tomtom", "geoapify", "osm", "apple"],
    "hours": ["google", "mock", "tomtom", "geoapify", "osm"],
}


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
    osm_url: str
    found_on: str
    google_place_id: str
    apple_place_id: str
    osm_id: str
    geoapify_id: str
    tomtom_id: str
    chain: bool
    first_seen: str
    last_updated: str


@dataclass
class _Group:
    rows: dict[str, sqlite3.Row] = field(default_factory=dict)   # source -> row

    @property
    def anchor(self) -> sqlite3.Row:
        for s in ANCHOR_ORDER:
            if s in self.rows:
                return self.rows[s]
        raise ValueError("empty group")


def build_leads(rows: list[sqlite3.Row], include_closed: bool = False) -> list[Lead]:
    """Turn stored places into one lead per restaurant, all sources combined."""
    groups = [_Group({r["source"]: r}) for r in rows if r["source"] in ("google", "mock")]
    buckets: dict[tuple[int, int], list[int]] = {}

    def index(i: int) -> None:
        a = groups[i].anchor
        buckets.setdefault((round(a["lat"] * BUCKET), round(a["lng"] * BUCKET)), []).append(i)

    for i in range(len(groups)):
        index(i)

    for source in SECONDARY:
        for r in (r for r in rows if r["source"] == source):
            by, bx = round(r["lat"] * BUCKET), round(r["lng"] * BUCKET)
            best, best_score = None, 0.0
            dupe_score = 0.0
            for dy in (-2, -1, 0, 1, 2):
                for dx in (-2, -1, 0, 1, 2):
                    for i in buckets.get((by + dy, bx + dx), []):
                        g = groups[i]
                        a = g.anchor
                        s = is_same_place(r["name"], r["lat"], r["lng"], a["name"], a["lat"], a["lng"])
                        if not s and same_phone(r, a) and name_score(r["name"], a["name"]) >= 0.8                                 and haversine_m(r["lat"], r["lng"], a["lat"], a["lng"]) <= PHONE_MATCH_M:
                            s = 0.8   # pins disagree (e.g. a casino address), but same name and phone
                        if source in g.rows:
                            # this lead already has a row from this source: r may be a duplicate entry
                            other = g.rows[source]
                            if haversine_m(r["lat"], r["lng"], other["lat"], other["lng"]) <= 60:
                                dupe_score = max(dupe_score, s)
                            continue
                        if s > best_score:
                            best, best_score = i, s
            if best is not None:
                groups[best].rows[source] = r
            elif dupe_score >= 0.9:
                continue   # the same source listed this place twice: keep the first
            else:
                groups.append(_Group({source: r}))
                index(len(groups) - 1)

    # A chain: either source tags a brand, or the same name appears at CHAIN_MIN_LOCATIONS+ places.
    name_counts = Counter(normalize_name(g.anchor["name"]) for g in groups)
    leads = [_lead(g, name_counts) for g in groups if not is_venue(g)]
    leads = [l for l in leads if zip_fits_state(l.zip, l.state)]
    if not include_closed:
        leads = [l for l in leads if l.business_status.lower() != "closed permanently"]
    leads.sort(key=lambda l: (l.zip, l.name.lower()))
    return leads


# 5, not 3: local groups like Lotus of Siam or Tacotarian run 2-4 spots and are still good leads.
CHAIN_MIN_LOCATIONS = 5
# National brands with only a few Las Vegas spots and no brand tag in the map data.
KNOWN_CHAINS = {
    "wing street", "sees candies", "earl of sandwich", "randys donuts", "bobbys burgers by bobby flay",
    "guy fieris flavortown kitchen", "great american bagel bakery", "nascar refuel tenders burgers",
    "mlb ballpark bites", "mgm resorts international", "thrifty ice cream",
    "rosatis pizza", "swig", "huey magoos", "huey magoos chicken tenders",
}

# TomTom files wedding chapels, banquet halls and event planners under "restaurant".
VENUE_WORDS = re.compile(r"\b(chapel|wedding|weddings|banquet|events?\s+cent(er|re)|events|golf club)\b", re.I)
TOMTOM_BANQUET = 7315146


def is_venue(g: "_Group") -> bool:
    """True for chapels, banquet halls, event planners and golf clubs: not restaurant leads."""
    if VENUE_WORDS.search(g.anchor["name"] or ""):
        return True
    tt = g.rows.get("tomtom")
    if tt is None or len(g.rows) > 1:   # another source also calls it a restaurant: keep it
        return False
    try:
        ids = [c.get("id") for c in (json.loads(tt["raw"] or "{}").get("poi") or {}).get("categorySet", [])]
    except ValueError:
        return False
    return TOMTOM_BANQUET in ids


def has_brand(row: sqlite3.Row) -> bool:
    """True when the source itself says this place belongs to a brand (chain)."""
    try:
        raw = json.loads(row["raw"] or "{}")
    except ValueError:
        return False
    if row["source"] == "tomtom":
        return bool((raw.get("poi") or {}).get("brands"))
    if row["source"] in ("geoapify", "osm"):
        tags = ((raw.get("datasource") or {}).get("raw") or {}) if row["source"] == "geoapify" else (raw.get("tags") or {})
        return bool(tags.get("brand") or tags.get("brand:wikidata"))
    return False


PHONE_MATCH_M = 350


def same_phone(a: sqlite3.Row, b: sqlite3.Row) -> bool:
    da, db = (re.sub(r"\D", "", x["phone"] or "")[-10:] for x in (a, b))
    return len(da) == 10 and da == db


def zip_fits_state(zip_code: str, state: str) -> bool:
    prefixes = STATE_ZIP_PREFIXES.get((state or "").upper())
    if not prefixes or not zip_code:
        return True   # nothing to check against
    return zip_code.startswith(prefixes)


def _pick(g: _Group, column: str) -> str:
    for s in PRIORITY[column]:
        r = g.rows.get(s)
        if r is not None and r[column]:
            return r[column]
    return ""


def _lead(g: _Group, name_counts: Counter | None = None) -> Lead:
    gr = g.rows.get("google") or g.rows.get("mock")
    ar, orow = g.rows.get("apple"), g.rows.get("osm")
    if "mock" in g.rows:
        found = "SAMPLE"
    else:
        found = " + ".join(SOURCE_LABELS[s] for s in LABEL_ORDER if s in g.rows)
    present = list(g.rows.values())
    return Lead(
        name=_pick(g, "name"),
        cuisine=_pick(g, "cuisine"),
        phone=_pick(g, "phone"),
        website=_pick(g, "website"),
        address=_pick(g, "address"),
        city=_pick(g, "city"),
        state=_pick(g, "state"),
        zip=_pick(g, "zip"),
        rating=gr["rating"] if gr is not None else None,
        rating_count=gr["rating_count"] if gr is not None else None,
        price_level=(gr["price_level"] if gr is not None else "") or "",
        business_status=(gr["business_status"] if gr is not None else "") or "",
        hours=_pick(g, "hours"),
        google_maps_url=(gr["maps_url"] if gr is not None else "") or "",
        apple_maps_url=(ar["maps_url"] if ar is not None else "") or "",
        osm_url=(orow["maps_url"] if orow is not None else "") or "",
        found_on=found,
        google_place_id=gr["source_id"] if gr is not None else "",
        apple_place_id=ar["source_id"] if ar is not None else "",
        osm_id=orow["source_id"] if orow is not None else "",
        geoapify_id=g.rows["geoapify"]["source_id"] if "geoapify" in g.rows else "",
        tomtom_id=g.rows["tomtom"]["source_id"] if "tomtom" in g.rows else "",
        chain=any(has_brand(r) for r in present)
        or normalize_name(g.anchor["name"]) in KNOWN_CHAINS
        or (name_counts or {}).get(normalize_name(g.anchor["name"]), 1) >= CHAIN_MIN_LOCATIONS,
        first_seen=min(r["first_seen"] for r in present)[:10],
        last_updated=max(r["last_seen"] for r in present)[:10],
    )
