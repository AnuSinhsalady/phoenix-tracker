"""Adds researched new-restaurant leads (a CSV from the research merge) to the CRM as status "New".

Run:  .venv\\Scripts\\python.exe crm\\import_new_leads.py <leads.csv> --dry-run   (shows what it would do, changes nothing)
      .venv\\Scripts\\python.exe crm\\import_new_leads.py <leads.csv>             (adds them)

Safe to re-run: a restaurant that is already in the CRM (same phone, or same street address and a similar name)
is skipped, so a second run adds nothing. Only rows whose priority starts with 1 or 2 are read (hot and likely new).

Before adding, it drops what isn't a lead for a restaurant POS: national chains, hotel and casino kitchens,
supermarket counters, water stores, gyms and sports venues, and anything outside the Las Vegas valley.

The new-business signal is kept so the Outreach page can tell a new restaurant (congrats email) from an old one:
- a real date (first health inspection, license date, opening date) goes in licensed_on, marked as an estimate;
- "planned" or "opening soon" goes in as a Pending license, which shows "Opening soon".
license_no is left empty on purpose: import_licenses.py clears license fields on rows that have a license number
but are not on a license list, and that would wipe these dates.
"""
import argparse
import csv
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from phoenix_leads.merge import name_score, normalize_name  # noqa: E402
from import_licenses import addr_key, match_phone, tidy_name, tidy_phone  # noqa: E402
from migrate import connect  # noqa: E402

VALLEY = {"las vegas", "henderson", "north las vegas", "boulder city"}   # Primm, Laughlin and Mesquite are too far to visit

# National or regional chains and corporate groups: they buy registers centrally, not one store at a time.
CHAINS = re.compile(r"\b(cava|chuy'?s|costa vida|black bear diner|sbarro|rally'?s|first watch|better buzz|chatime|"
                    r"paris baguette|l ?& ?l hawaiian|mo'?bettahs|zippy'?s|salad and go|huey magoo'?s|those guys pies|"
                    r"waba grill|great greek|pt'?s|bourbon street)\b", re.I)
# Not a restaurant that picks its own register: hotel, casino and campus kitchens, shops with a food counter, gyms, trucks.
NOT_A_LEAD = re.compile(r"(jiu jitsu|athletic complex|\bsphere\b|lied library|rex center|adorn events|candy cove|banquet|"
                        r"eurest|golden nugget|marriott|sleep inn|waldorf|embassy suites|green valley ranch|\btpc\b|"
                        r"\b(key|life|alka) water\b|el super|supermarkets?|superior grocers|smith.?s #|unified container|"
                        r"on wheels)", re.I)

SOURCE_NAMES = {"Health permit": "Health permit (Southern Nevada Health District)",
                "Henderson license layer": "Henderson business license",
                "Clark County new-business list": "Clark County new-business list (research)",   # not the license-list names import_licenses.py refreshes and prunes
                "Opening announcement": "Opening announcement"}
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
DATE_IN_SIGNAL = re.compile(r"(?:initial permit inspection|first inspection|recently opened[^0-9]*|license issued|"
                            r"license applied|license month listed|opened)\s*:?\s*(\d{4}-\d{2}-\d{2})")


def tidy(name: str) -> str:
    name = tidy_name(name)
    name = re.sub(r"(?<=[A-Za-z])'S\b", "'s", name)           # "Zippy'S" -> "Zippy's"
    name = re.sub(r"\s+-\s+Restaurant$", "", name)            # health files add "- Restaurant" to the name
    name = re.sub(r"\bBbq\b", "BBQ", name)
    name = re.sub(r"\bLv\b", "LV", name)
    return name.strip()


def opening_signal(signal: str) -> tuple[date | None, bool]:
    """(a date the restaurant opened or was licensed, whether it is still only planned)."""
    d = DATE_IN_SIGNAL.search(signal)
    when = date.fromisoformat(d.group(1)) if d else None
    month = re.search(r"recently opened:\s*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(\d{4})", signal, re.I)
    if not when and month:   # "recently opened: July 2026": only the month is known
        when = date(int(month.group(2)), MONTHS.index(month.group(1).lower()) + 1, 1)
    if when and when > date.today() and "opening soon" not in signal:
        return when, True
    planned = bool(re.search(r"\b(planned|opening soon|coming soon)\b", signal)) and not (when and when <= date.today() and "recently opened" in signal)
    return (None if planned else when), planned


def house(address: str) -> str:
    m = re.match(r"\s*(\d+)", address or "")
    return m.group(1) if m else ""


def load(path: Path) -> list[dict]:
    rows = [r for r in csv.DictReader(open(path, encoding="utf-8-sig")) if r["priority"].strip().startswith(("1", "2"))]
    for r in rows:
        r["name"] = tidy(r["name"])
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("csv", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    dry = ap.parse_args().dry_run
    rows = load(ap.parse_args().csv)

    kept, dropped = [], []
    for r in rows:
        if r["city"].strip().lower() not in VALLEY:
            dropped.append((r, "outside the valley"))
        elif CHAINS.search(r["name"]):
            dropped.append((r, "chain"))
        elif NOT_A_LEAD.search(r["name"]):
            dropped.append((r, "not a restaurant lead"))
        else:
            kept.append(r)

    # The same place found by two sources under slightly different names (rows are sorted hot first, so the hotter one stays).
    unique = []
    for r in kept:
        twin = next((u for u in unique if house(u["address"]) and house(u["address"]) == house(r["address"])
                     and u["city"] == r["city"] and name_score(u["name"], r["name"]) >= 0.6), None)
        if twin:
            dropped.append((r, f"same place as {twin['name']}"))
        else:
            unique.append(r)

    with connect() as pg:
        crm = pg.execute("SELECT id, name, phone, address, zip FROM restaurants").fetchall()
        by_phone, by_addr, by_name = {}, {}, {}
        for rid, name, phone, address, zip_ in crm:
            by_name.setdefault(normalize_name(name), name)
            if match_phone(phone):
                by_phone[match_phone(phone)] = name
            k = addr_key(address, zip_)
            if k:
                by_addr.setdefault(k, []).append(name)
        todo = []
        for r in unique:
            hit = by_phone.get(match_phone(r["phone"])) if match_phone(r["phone"]) else None
            k = addr_key(r["address"], r["zip"])
            if not hit and k:
                hit = next((n for n in by_addr.get(k, []) if name_score(n, r["name"]) >= 0.5), None)
            if not hit and not house(r["address"]):   # no street number to match on (announcements): same name is the best test
                hit = by_name.get(normalize_name(r["name"]))
            if hit:
                dropped.append((r, f"already in the CRM as {hit}"))
            else:
                todo.append(r)

        print(f"Read {len(rows)} hot and likely-new rows. Dropped {len(dropped)}, adding {len(todo)}.")
        for r, why in dropped:
            print(f"  skip  {r['name'][:38]:38} {r['city'][:15]:15} {why}")
        print(f"\nAdding {len(todo)}:")
        for r in todo:
            print(f"  add   {r['name'][:38]:38} {r['city'][:15]:15} {r['priority'][0]} {r['sources'][:30]}")
        if dry:
            print("\nDry run: nothing changed.")
            return

        with pg.transaction(), pg.cursor() as cur:
            for r in todo:
                when, planned = opening_signal(r["signal"])
                found = " + ".join(SOURCE_NAMES.get(s.strip(), s.strip()) for s in r["sources"].split(";"))
                overture = "Overture" in r["sources"]
                email = r["email"] if r["email"] and not r["email"].lower().startswith(("info@", "contact@")) else None
                rid = cur.execute(
                    "INSERT INTO restaurants(name, phone, email, address, city, zip, website, found_on, lat, lng, "
                    "license_source, license_status, licensed_on, licensed_on_estimated) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                    (r["name"], tidy_phone(r["phone"]) or None, email, r["address"] or None, r["city"] or None,
                     r["zip"] or None, None if overture else (r["website"] or None), found,
                     float(r["lat"]) if r["lat"] else None, float(r["lng"]) if r["lng"] else None,
                     (found if (when or planned) else None), "Pending" if planned else None, when, bool(when))).fetchone()[0]
                note = f"Added from research ({found}): {r['signal']}."
                if r["owner"]:
                    note += f" Owner or operator: {r['owner']}."
                if overture:
                    note += " Overture Maps also lists it; its website and contact details are unverified."
                cur.execute("INSERT INTO activities(restaurant_id, type, body) VALUES (%s, 'import', %s)", (rid, note))
        print(f"\nSaved: {len(todo)} new restaurants added as New.")


if __name__ == "__main__":
    main()
