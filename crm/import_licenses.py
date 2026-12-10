"""Adds business license dates to the CRM's restaurants, and new restaurants that just got licensed.

Run:  .venv\\Scripts\\python.exe crm\\import_licenses.py            (safe to re-run: updates in place)
      .venv\\Scripts\\python.exe crm\\import_licenses.py --dry-run  (shows what it would do, changes nothing)

Two public sources, because "Las Vegas" is two licensing offices:
- City of Las Vegas (Downtown, Arts District, Summerlin): its open data business license list. It has no
  dates, but license numbers run in order (G73-..., then G74-...), so the month is estimated from the number.
- Clark County (the Strip, Paradise, Spring Valley, Enterprise...): monthly "New Businesses" PDFs, exact month.
  The county removes lists older than about a year, so downloaded PDFs are kept in data/licenses/.

A restaurant is matched to a license by phone number, or by street address plus a similar name.
Recently licensed restaurants that aren't in the CRM yet (not on the maps) are added as new leads.
"""
import json
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import pypdf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from phoenix_leads.merge import KNOWN_CHAINS, name_score, normalize_name  # noqa: E402
from migrate import connect  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "licenses"
UA = {"User-Agent": "phoenix-leads-crm/1.0"}

CITY_API = "https://services1.arcgis.com/F1v0ufATbBQScMtY/arcgis/rest/services/Business_Licenses_OpenData/FeatureServer/0"
CITY_TYPES = ["Restaurant", "Food Services or Cafe", "Limited Food Services",
              "Restaurant with Alcohol (not effective as of 4/11/2022)", "Tavern-Limited (not effective as of 4/11/2022)"]
CITY_LIVE = {"Active", "Issued", "Pending", "Temp Active"}
# The city's planning reports show about 4,850-4,900 new licenses a year (2021: 4,826; 2022: 4,881).
CITY_PER_MONTH = 4880 / 12
CITY_DATED_SERIES = range(70, 100)        # G70 onwards (about 2019+); older series are left undated

COUNTY_PAGE = "https://www.clarkcountynv.gov/business/doing_business_with_clark_county/new-businesses"
COUNTY_FOOD = re.compile(r"^(Food Services - Restaurants|Liquor - Restaurant|Liquor - Tavern With Restaurant|Restaurant -|"
                         r"Supper Club|Take-Out Food)", re.I)
MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}

# Not leads: food trucks and caterers, and outlets inside casinos and resorts (the property buys the POS).
NOT_A_RESTAURANT = re.compile(r"\b(travel(l)?ing|mobile|cater(ing|er|s)?|food truck|truck|vending|vendor|casino|resort)\b", re.I)
LIST_SOURCES = ["City of Las Vegas license list", "Clark County new business list"]
NEW_LEAD_MONTHS = 12   # newly licensed restaurants from the last 12 months become leads if not in the CRM yet
STREET_WORDS = {"n", "s", "e", "w", "north", "south", "east", "west", "st", "street", "ave", "avenue", "blvd", "boulevard",
                "rd", "road", "dr", "drive", "ste", "suite", "unit", "pkwy", "parkway", "ln", "lane", "way", "hwy", "highway"}


def fetch(url: str, tries: int = 4) -> bytes:
    """GET with retries. The city's map server sometimes answers 304 'not modified' to a plain request."""
    for attempt in range(tries):
        try:
            busted = url + ("&" if "?" in url else "?") + f"_={time.time_ns()}" if attempt else url
            req = urllib.request.Request(busted, headers={**UA, "Cache-Control": "no-cache"})
            return urllib.request.urlopen(req, timeout=90).read()
        except (urllib.error.HTTPError, urllib.error.URLError) as err:
            if attempt == tries - 1:
                raise
            time.sleep(2 * (attempt + 1)) if not isinstance(err, urllib.error.HTTPError) or err.code != 304 else None


def digits(phone) -> str:
    return re.sub(r"\D", "", phone or "")[-10:]


def addr_key(address, zip_code):
    m = re.match(r"\s*(\d+)\s+(.*)", address or "")
    if not m:
        return None
    words = [w for w in re.sub(r"[^a-z0-9 ]", " ", m.group(2).lower()).split() if w not in STREET_WORDS]
    return m.group(1), words[0] if words else "", (zip_code or "")[:5]


def brand(name: str) -> str:
    """Name without store numbers or company suffixes, for spotting chains: '7-ELEVEN STORE #42923A' -> '7 eleven'."""
    name = re.sub(r"#\s*\S+|\b(store|llc|inc|corp|co|ltd|no)\b\.?", " ", name or "", flags=re.I)
    return normalize_name(name)


def tidy_name(name: str) -> str:
    """'JOAQUINA\ufffdS KITCHEN' -> "Joaquina's Kitchen": fix the city data's broken apostrophes, soften ALL CAPS."""
    name = re.sub(r"(?<=\w)\ufffd(?=\w)", "'", name or "").replace("\ufffd", "")
    return " ".join(w.capitalize() for w in name.split()) if name.isupper() else name


def tidy_phone(phone: str) -> str:
    """'(702)636-7111' -> '+1 702-636-7111', the format the map data uses."""
    d = digits(phone)
    return f"+1 {d[:3]}-{d[3:6]}-{d[6:]}" if len(d) == 10 else (phone or "")


# ---------- City of Las Vegas ----------
def city_licenses() -> list[dict]:
    where = "Type_of_Business IN (%s)" % ",".join("'%s'" % t.replace("'", "''") for t in CITY_TYPES)
    rows, offset = [], 0
    while True:
        q = urllib.parse.urlencode({"where": where, "outFields": "*", "resultOffset": offset, "resultRecordCount": 1000,
                                    "orderByFields": "ObjectId", "f": "json"})
        feats = json.loads(fetch(f"{CITY_API}/query?{q}"))["features"]
        rows += [f["attributes"] for f in feats]
        if len(feats) < 1000:
            return rows
        offset += 1000


def city_timeline(today: date) -> dict[int, tuple[float, float]]:
    """Month number (months since year 0) at which each G series started, from the highest number used in it."""
    top = {}
    for s in CITY_DATED_SERIES:
        q = urllib.parse.urlencode({"where": f"License__ LIKE 'G{s}-%'", "f": "json", "outStatistics": json.dumps(
            [{"statisticType": "max", "onStatisticField": "License__", "outStatisticFieldName": "hi"}])})
        hi = json.loads(fetch(f"{CITY_API}/query?{q}"))["features"][0]["attributes"]["hi"]
        if not hi:
            break
        top[s] = int(hi.split("-")[1])
    now = today.year * 12 + today.month - 1
    starts, end = {}, now
    for s in sorted(top, reverse=True):          # newest series ends today; each older one ends where the next began
        start = end - top[s] / CITY_PER_MONTH
        starts[s] = start
        end = start
    return starts


def city_date(license_no: str, starts: dict) -> date | None:
    m = re.match(r"G(\d+)-(\d+)", license_no or "")
    if not m or int(m.group(1)) not in starts:
        return None
    month = int(starts[int(m.group(1))] + int(m.group(2)) / CITY_PER_MONTH)
    return date(month // 12, month % 12 + 1, 1)


# ---------- Clark County ----------
def county_licenses() -> list[dict]:
    CACHE.mkdir(parents=True, exist_ok=True)
    page = fetch(COUNTY_PAGE).decode("utf-8", "replace")
    for url in sorted(set(re.findall(r'href="([^"]+new-businesses[^"]*\.pdf)"', page, re.I))):
        f = CACHE / url.rsplit("/", 1)[1]
        if not f.exists():
            f.write_bytes(fetch(url.replace("&amp;", "&")))
    line_re = re.compile(r"^(\d+) (.+?) (\(\d{3}\) ?\d{3}-\d{4}) (.+)$")
    addr_re = re.compile(r"^(.*?)\s(\d+[A-Z]?\s.+?)\s([A-Za-z .]+?)\sNV\s(\d{5})$")
    rows = []
    for f in sorted(CACHE.glob("new-businesses-*.pdf")):
        m = re.search(r"new-businesses-([a-z]+)-(\d{4})", f.name)
        month = date(int(m.group(2)), MONTHS[m.group(1)[:3]], 1)
        text = "\n".join(p.extract_text() or "" for p in pypdf.PdfReader(f).pages)
        for line in text.splitlines():
            lm = line_re.match(re.sub(r"\s+", " ", line).strip())
            if not lm or not COUNTY_FOOD.match(lm.group(4)):
                continue
            idx, chunk, phone, category = lm.groups()
            am = addr_re.match(chunk)
            name, address, city, zip_code = am.groups() if am else (chunk, "", "", "")
            rows.append({"no": f"Clark County {month:%Y-%m} #{idx}", "name": name.strip(), "address": address, "city": city,
                         "zip": zip_code, "phone": phone, "category": category, "month": month})
    return rows


def main() -> None:
    dry = "--dry-run" in sys.argv
    today = date.today()
    print("Downloading City of Las Vegas licenses...")
    city = city_licenses()
    starts = city_timeline(today)
    print(f"  {len(city)} food licenses; series dated: " + ", ".join(
        f"G{s} from {date(int(v) // 12, int(v) % 12 + 1, 1):%b %Y}" for s, v in sorted(starts.items())[-4:]))
    print("Reading Clark County new-business lists...")
    county = county_licenses()
    print(f"  {len(county)} new restaurant licenses, {min(r['month'] for r in county):%b %Y} to {max(r['month'] for r in county):%b %Y}")

    # One shape for both: newest first, so the first match per restaurant is its latest license.
    lic = [{"no": r["License__"], "source": "City of Las Vegas", "status": r["Status"], "name": r["Business_Name"] or "",
            "address": r["Address"], "zip": r["Zip_Code"], "phone": r["Phone"], "on": city_date(r["License__"], starts),
            "estimated": True, "live": r["Status"] in CITY_LIVE, "city": "Las Vegas"} for r in city]
    lic += [{"no": r["no"], "source": "Clark County", "status": "New business", "name": r["name"], "address": r["address"],
             "zip": r["zip"], "phone": r["phone"], "on": r["month"], "estimated": False, "live": True, "city": r["city"]} for r in county]
    lic.sort(key=lambda x: (x["live"], x["on"] or date.min), reverse=True)

    with connect() as pg:
        rest = pg.execute("SELECT id, name, phone, address, zip, license_no FROM restaurants").fetchall()
        # Leads added earlier from a license list (id -> license number), and which of them someone has worked on.
        from_lists = dict(pg.execute("SELECT id, license_no FROM restaurants WHERE found_on = ANY(%s)", (LIST_SOURCES,)).fetchall())
        touched = {rid for (rid,) in pg.execute(
            "SELECT id FROM restaurants r WHERE found_on = ANY(%s) AND (status <> 'New' OR assigned_to IS NOT NULL "
            "OR EXISTS (SELECT 1 FROM activities a WHERE a.restaurant_id = r.id AND a.type <> 'import') "
            "OR EXISTS (SELECT 1 FROM reminders m WHERE m.restaurant_id = r.id))", (LIST_SOURCES,))}
        by_phone, by_addr = defaultdict(list), defaultdict(list)
        for r in rest:
            if digits(r[2]):
                by_phone[digits(r[2])].append(r)
            if addr_key(r[3], r[4]):
                by_addr[addr_key(r[3], r[4])].append(r)

        # Match licenses to restaurants from the maps (leads that came from a license list carry their own).
        best, used = {}, set()
        for L in lic:
            hits = [(r, 0.5) for r in by_phone.get(digits(L["phone"]), []) if digits(L["phone"])]
            hits += [(r, 0.75) for r in by_addr.get(addr_key(L["address"], L["zip"]), [])]
            for r, need in hits:
                if r[0] in from_lists or r[0] in best or not L["live"]:
                    continue
                if name_score(L["name"], r[1]) >= need:
                    best[r[0]] = L
                    used.add(L["no"])

        # Chains aren't leads: names with 5+ map listings or 5+ licenses, plus the known list.
        places = sqlite3.connect(ROOT / "data" / "leads.db").execute("SELECT name FROM places WHERE category = 'restaurants'")
        counts = Counter(brand(n) for (n,) in places) + Counter(brand(L["name"]) for L in lic)
        chains = {n for n, c in counts.items() if c >= 5 and n} | KNOWN_CHAINS
        chain_tokens = [set(c.split()) for c in chains]

        def is_chain(name: str) -> bool:
            """'COLD STONE' (chain: 'cold stone creamery'), 'SUNCOAST - HUEY MAGOOS CHICKEN TENDERS' (chain: 'huey magoos')."""
            b = brand(name)
            t = set(b.split())
            if b in chains:
                return True
            for c in chain_tokens:
                if len(c) >= 2 and (c <= t or (len(t) >= 2 and t <= c)):
                    return True
                if len(c) == 1 and len(next(iter(c))) >= 5 and b.split()[:1] == list(c):
                    return True
            return False

        m = today.year * 12 + today.month - 1 - NEW_LEAD_MONTHS
        cutoff = date(m // 12, m % 12 + 1, 1)          # first day of the month, 12 months ago
        seen_new, wanted = set(), {}
        for L in lic:
            key = (brand(L["name"]), digits(L["phone"]) or addr_key(L["address"], L["zip"]))
            if (L["no"] in used or not L["live"] or not L["on"] or L["on"] < cutoff or not L["address"]
                    or L["city"].strip().lower() != "las vegas" or key in seen_new
                    or NOT_A_RESTAURANT.search(L["name"]) or is_chain(L["name"])):
                continue
            seen_new.add(key)
            wanted[L["no"]] = L
        new = [L for no, L in wanted.items() if no not in from_lists.values()]
        stale = [rid for rid, no in from_lists.items() if no not in wanted and rid not in touched]

        recent = sum(1 for L in best.values() if L["on"] and L["on"] >= cutoff)
        print(f"Matched {len(best)} of {len(rest) - len(from_lists)} map restaurants to a license ({recent} licensed in the last 12 months).")
        print(f"Newly licensed restaurants not on the maps: {len(wanted)} ({len(new)} to add, {len(stale)} no longer qualify)")
        for L in new[:8]:
            print(f"  {L['on']:%b %Y}  {L['name'][:40]:40s} {L['address'][:32]:32s} ({L['source']})")
        if dry:
            print("Dry run: nothing changed.")
            return

        with pg.transaction():
            pg.execute("UPDATE restaurants SET license_no = NULL, license_source = NULL, license_status = NULL, "
                       "licensed_on = NULL, licensed_on_estimated = false WHERE license_no IS NOT NULL "
                       "AND found_on <> ALL(%s)", (LIST_SOURCES,))
            with pg.cursor() as cur:
                cur.executemany("UPDATE restaurants SET license_no = %s, license_source = %s, license_status = %s, "
                                "licensed_on = %s, licensed_on_estimated = %s WHERE id = %s",
                                [(L["no"], L["source"], L["status"], L["on"], L["estimated"] and L["on"] is not None, rid)
                                 for rid, L in best.items()])
                # Leads that came from a license list: refresh their license status (Pending -> Active...).
                cur.executemany("UPDATE restaurants SET license_status = %s WHERE license_no = %s AND found_on = ANY(%s)",
                                [(L["status"], no, LIST_SOURCES) for no, L in wanted.items() if no in from_lists.values()])
                # Remove list leads that no longer qualify, but only ones nobody has worked on.
                if stale:
                    cur.execute("DELETE FROM restaurants WHERE id = ANY(%s)", (stale,))
                for L in new:
                    found = LIST_SOURCES[0] if L["source"] == "City of Las Vegas" else LIST_SOURCES[1]
                    rid = cur.execute(
                        "INSERT INTO restaurants(name, phone, address, city, zip, found_on, license_no, license_source, "
                        "license_status, licensed_on, licensed_on_estimated) VALUES (%s, %s, %s, 'Las Vegas', %s, %s, %s, %s, %s, %s, %s) "
                        "RETURNING id",
                        (tidy_name(L["name"]), tidy_phone(L["phone"]), L["address"], L["zip"], found,
                         L["no"], L["source"], L["status"], L["on"], L["estimated"])).fetchone()[0]
                    when = f"{'about ' if L['estimated'] else ''}{L['on']:%B %Y}"
                    cur.execute("INSERT INTO activities(restaurant_id, type, body) VALUES (%s, 'import', %s)",
                                (rid, f"Newly licensed ({when}, {L['source']}, license {L['no']}): not on the maps yet. "
                                      "May still be getting ready to open."))
        print(f"Saved: {len(best)} license dates, {len(new)} new leads added, {len(stale)} removed.")


if __name__ == "__main__":
    main()
