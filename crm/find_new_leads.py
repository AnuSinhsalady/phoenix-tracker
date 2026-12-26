"""Finds newly opened restaurants in two public sources and writes them to a CSV for import_new_leads.py.

Run:  .venv\\Scripts\\python.exe crm\\find_new_leads.py
      .venv\\Scripts\\python.exe crm\\import_new_leads.py data\\research\\new_leads_<date>.csv --dry-run

- Southern Nevada Health District: its public restaurant file (about 14 MB). A restaurant counts as new when its first
  inspection, or its opening permit inspection, was in the last 12 months. No phone numbers in this file.
- City of Henderson: its public business license map layer. Counts as new when applied for in the last 12 months.

This only reads. The CRM is not touched here; import_new_leads.py drops chains and places already in the CRM.
The health file is downloaded again only when the district has published a newer one.
"""
import csv
import io
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from import_licenses import NOT_A_RESTAURANT  # noqa: E402
from phoenix_leads.merge import KNOWN_CHAINS, is_national_chain, normalize_name  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "research"
UA = {"User-Agent": "phoenix-leads-crm/1.0"}
HEALTH_ZIP = "https://www.southernnevadahealthdistrict.org/restaurants/download/restaurants.zip"
HENDERSON = "https://maps.cityofhenderson.com/arcgis/rest/services/public/BusLicense/MapServer/4/query"
COLUMNS = ["priority", "name", "address", "zip", "city", "phone", "email", "website", "owner", "signal", "sources", "found_by", "lat", "lng"]

KEEP_CATEGORIES = {"Restaurant", "Snack Bar", "Barbeque", "Buffet", "General Food Service"}
OPENING_INSPECTION = "935"   # the inspection a place must pass to get its permit
# Inside another business, which buys the register: resorts, stores, schools, hospitals.
INSIDE = re.compile(r"casino|resort|hotel|stadium|arena|airport|convention|food court|\bmgm\b|caesars|wynn|venetian|bellagio|cosmopolitan|"
                    r"\baria\b|palazzo|mandalay|luxor|excalibur|planet hollywood|paris las vegas|flamingo|linq|harrah|treasure island|fontainebleau", re.I)
STORE_OR_SCHOOL = re.compile(r"7[- ]?eleven|circle k|\bstore\b|snack bar|hot deli|grocery|walgreens|\bcvs\b|elementary|school|hospital|church|"
                             r"senior|child ?care|\bfoh\b|\bboh\b|wait station|cafeteria|\bprep\b|99 ranch|smith'?s|albertson|walmart|costco|"
                             r"food 4 less|\bvons\b|sprouts|whole foods", re.I)


def is_chain(name: str) -> bool:
    short = re.sub(r"\s*[-@#].*$", "", name)
    return normalize_name(name) in KNOWN_CHAINS or is_national_chain(name) or is_national_chain(short)


def health_file() -> Path:
    """The newest health file, downloaded only if it isn't here yet. Each release keeps its own folder."""
    with urllib.request.urlopen(urllib.request.Request(HEALTH_ZIP, headers=UA, method="HEAD"), timeout=30) as r:
        released = parsedate_to_datetime(r.headers["Last-Modified"]).date()
    path = OUT / "snhd" / f"released-{released}" / "restaurants.zip"
    if path.exists():
        print(f"Health file: the {released} release, already used before (nothing newer published).")
    else:
        print(f"Health file: downloading the {released} release...")
        path.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(urllib.request.Request(HEALTH_ZIP, headers=UA), timeout=100) as r:
            data = r.read()
        part = path.with_suffix(".part")
        part.write_bytes(data)
        part.replace(path)
    return path


def health_leads(path: Path, since: str) -> list[dict]:
    with zipfile.ZipFile(path) as z:   # read in place: nothing from the download is unpacked onto the disk
        def table(name):
            with z.open(name) as f:
                yield from csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig", errors="replace", newline=""), delimiter=";")
        first, opened = {}, {}
        for r in table("restaurant_inspections.csv"):
            day, permit = (r["inspection_date"] or "")[:10], r["permit_number"]
            if not day:
                continue
            first[permit] = min(day, first.get(permit, day))
            if r["inspection_type_id"] == OPENING_INSPECTION:
                opened[permit] = min(day, opened.get(permit, day))
        names = {r["category_id"]: r["category_name"] for r in table("restaurant_categories.csv")}
        kinds = defaultdict(set)
        for r in table("restaurant_pe_category_xref.csv"):
            kinds[r["PE"]].add(names.get(r["category_id"], ""))
        leads = []
        for r in table("restaurant_establishments.csv"):
            permit, name = (r["permit_number"] or "").strip(), (r["restaurant_name"] or "").strip()
            if not permit or not name or r["record_status"] not in ("01", "04", "") or not kinds[r["PE"]] & KEEP_CATEGORIES:
                continue
            start, visit = opened.get(permit, ""), first.get(permit, "")
            if max(start, visit) < since or (visit and visit < since and not start >= since):
                continue
            if (re.search(r"DELET|CLOSED|\bN/?A\b", name, re.I) or INSIDE.search(f"{name} {r['location_name'] or ''}") or " @ " in name
                    or STORE_OR_SCHOOL.search(name) or NOT_A_RESTAURANT.search(name) or is_chain(name)):
                continue
            hot = start >= since
            leads.append(dict(priority="1 hot (new/opening)" if hot else "2 likely new", name=name, address=(r["address"] or "").strip(),
                              zip=(r["zip_code"] or "")[:5], city=(r["city_name"] or "").strip().title(), lat=r["latitude"], lng=r["longitude"],
                              signal=f"new health permit: initial permit inspection {start}" if hot else f"new health permit: first inspection {visit}",
                              sources="Health permit"))
    return leads


def henderson_leads(since: str) -> list[dict]:
    rows, offset = [], 0
    while True:
        query = dict(where="CASETYPE='Restaurant/Food Service'", outFields="*", returnGeometry="true", outSR=4326,
                     orderByFields="OBJECTID", resultOffset=offset, resultRecordCount=1000, f="json")
        with urllib.request.urlopen(urllib.request.Request(HENDERSON + "?" + urllib.parse.urlencode(query), headers=UA), timeout=60) as r:
            page = json.load(r)
        if "features" not in page:
            sys.exit(f"Henderson's license layer returned an error: {page.get('error')}")
        rows += page["features"]
        offset += len(page["features"])
        if not page["features"] or not page.get("exceededTransferLimit"):
            break
        time.sleep(1)
    leads = []
    for row in rows:
        r, where = row["attributes"], row.get("geometry") or {}
        applied = datetime.fromtimestamp((r["APPLICATIONDATE"] or 0) / 1000, timezone.utc).date().isoformat()
        name, scope = (r["DESCRIPTION"] or "").strip(), r["SCOPE"] or ""
        if applied < since or not name or r["LOCATION"] != "Commercial in COH" or is_chain(name) or NOT_A_RESTAURANT.search(name):
            continue
        if re.search(r"\b(mobile|pop[- ]?up|school|wholesal\w*|vendor)\b|inside ", scope, re.I):
            continue
        # '1331 W WARM SPRINGS RD-110-89014' is street-suite-ZIP
        parts = re.match(r"(.*?)-([^-]*)-(\d{5})$", (r["MAIN_ADDRESS_LINE1"] or "").strip())
        street, suite, zip_ = parts.groups() if parts else (r["MAIN_ADDRESS_LINE1"] or "", "", "")
        leads.append(dict(priority="2 likely new", name=name, address=street.strip() + (f" Ste {suite.strip()}" if suite.strip() else ""),
                          zip=zip_, city="Henderson", lat=where.get("y") or "", lng=where.get("x") or "", owner=r["OWNER"] or "",
                          signal=f"license applied {applied}", sources="Henderson license layer"))
    return leads


def main() -> None:
    since = (date.today() - timedelta(days=365)).isoformat()
    health = health_leads(health_file(), since)
    henderson = henderson_leads(since)
    print(f"New since {since}: {len(health)} from the health file, {len(henderson)} from Henderson licenses.")
    out = OUT / f"new_leads_{date.today()}.csv"
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, COLUMNS, restval="")
        w.writeheader()
        w.writerows(sorted(health + henderson, key=lambda r: (r["priority"], r["name"].lower())))
    print(f"Written to {out}")
    print("Next: import_new_leads.py with that file and --dry-run, to see which ones the CRM doesn't have yet.")


if __name__ == "__main__":
    main()
