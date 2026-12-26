"""Adds researched new-restaurant leads (a CSV from the research merge) to the CRM as status "New".

Run:  .venv\\Scripts\\python.exe crm\\import_new_leads.py <leads.csv> --dry-run   (shows what it would do, changes nothing)
      .venv\\Scripts\\python.exe crm\\import_new_leads.py <leads.csv>             (adds them)

Safe to re-run: a restaurant that is already in the CRM (same phone, or same street address and a similar name,
whatever the ZIP says) is skipped, so a second run adds nothing. Only rows whose priority starts with 1 or 2 are read (hot and likely new).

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
from import_licenses import STREET_WORDS, match_phone, tidy_name, tidy_phone  # noqa: E402
from migrate import connect  # noqa: E402

VALLEY = {"las vegas", "henderson", "north las vegas", "boulder city"}   # Primm, Laughlin and Mesquite are too far to visit

# National or regional chains and corporate groups: they buy registers centrally, not one store at a time.
CHAINS = re.compile(r"\b(cava|chuy'?s|costa vida|black bear diner|sbarro|rally'?s|first watch|better buzz|chatime|"
                    r"paris baguette|l ?& ?l hawaiian|mo'?bettahs|zippy'?s|salad and go|huey magoo'?s|those guys pies|"
                    r"waba grill|great greek|pt'?s|bourbon street|cafe zupas|cheba hut|mountain mike'?s|churromania|jersey mike'?s|"
                    r"dutch bros|slim chickens|dave'?s hot|steak n shake|fatburger|yogurtland|handel'?s|menchie'?s|baskin|"
                    r"dairy queen|cold stone|keke'?s|togo'?s|starbucks|slater'?s 50|angry chickz|7 brew)\b", re.I)
# Not a restaurant that picks its own register: hotel, casino and campus kitchens, shops with a food counter, gyms, trucks.
NOT_A_LEAD = re.compile(r"(jiu jitsu|athletic complex|\bsphere\b|lied library|rex center|adorn events|candy cove|banquet|"
                        r"eurest|golden nugget|marriott|sleep inn|waldorf|embassy suites|green valley ranch|\btpc\b|"
                        r"\b(key|life|alka) water\b|el super|supermarkets?|superior grocers|smith.?s #|unified container|"
                        r"on wheels|\bfitness\b|smoke shop|nutrici?t?ion|country club|golf club|club fortune|museum of|lounge$|"
                        r"\bamex\b|master kim)", re.I)

SOURCE_NAMES = {"Health permit": "Health permit (Southern Nevada Health District)",
                "Henderson license layer": "Henderson business license",
                "Clark County new-business list": "Clark County new-business list (research)",   # not the license-list names import_licenses.py refreshes and prunes
                "Opening announcement": "Opening announcement"}
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
DATE_IN_SIGNAL = re.compile(r"(?:initial permit inspection|first inspection|recently opened[^0-9]*|license issued|"
                            r"license applied|license month listed|opened)\s*:?\s*(\d{4}-\d{2}-\d{2})")


def tidy(name: str) -> str:
    name = re.sub(r"\s*\([^)]*\)", "", name)                 # "(2nd location)", "(brick and mortar)": notes, not the name an email should use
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
    month = re.search(r"recently opened:[^|]*?\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(\d{4})", signal, re.I)
    if not when and month:   # "recently opened: July 2026": only the month is known
        when = date(int(month.group(2)), MONTHS.index(month.group(1).lower()) + 1, 1)
    if when and when > date.today() and "opening soon" not in signal:
        return when, True
    planned = bool(re.search(r"\b(planned|opening soon|coming soon)\b", signal)) and not (when and when <= date.today() and "recently opened" in signal)
    return (None if planned else when), planned


def house(address: str) -> str:
    m = re.match(r"\s*(\d+)", address or "")
    return m.group(1) if m else ""


ORDINALS = dict(zip("first second third fourth fifth sixth seventh eighth ninth tenth".split(),
                    "1st 2nd 3rd 4th 5th 6th 7th 8th 9th 10th".split()), ft="fort")


def street(address: str) -> str:
    """The street's first real word: '401 S 6 th ST', '401 S 6th St' and '401 S Sixth St' are all '6th'."""
    text = re.sub(r"\b(\d+) (st|nd|rd|th)\b", r"\1\2", re.sub(r"[^a-z0-9 ]", " ", re.sub(r"^\s*\d+", "", (address or "").lower())))
    word = next((w for w in text.split() if w not in STREET_WORDS), "")
    return ORDINALS.get(word, word)


def on_the_strip(address: str) -> bool:
    """Las Vegas Blvd South 2500-4099: resorts and their malls, where the property or a corporate office picks the register."""
    m = re.match(r"\s*(\d+)\s+(?:s\.?\s+|south\s+)?las vegas\b(?! blvd n| north)", address or "", re.I)
    return bool(m) and 2500 <= int(m.group(1)) <= 4099


def same_place(name_a: str, address_a: str, name_b: str, address_b: str) -> bool:
    """Same building and a similar name, or the same name a few doors away. ZIP codes are ignored on purpose:
    the health, license and map files often give one address different ZIPs."""
    a, b = house(address_a), house(address_b)
    if not a or not b or street(address_a) != street(address_b):
        return False
    # "El Cantarito" is the "Cantarito Taqueria Y Karaoke" at the same address: a leading article doesn't count.
    bare_a, bare_b = (re.sub(r"^(el|la|los|las|the)\s+", "", n, flags=re.I) for n in (name_a, name_b))
    score = max(name_score(name_a, name_b), name_score(bare_a, bare_b))
    return score >= 0.6 if a == b else abs(int(a) - int(b)) <= 100 and score >= 0.95


def load(path: Path) -> list[dict]:
    rows = [r for r in csv.DictReader(open(path, encoding="utf-8-sig")) if r["priority"].strip().startswith(("1", "2"))]
    for r in rows:
        r["name"] = tidy(r["name"])
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("csv", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--skip", action="append", default=[], metavar="NAME", help="leave out this restaurant (repeatable), after checking the dry run by eye")
    args = ap.parse_args()
    dry, skip, rows = args.dry_run, {n.lower() for n in args.skip}, load(args.csv)

    kept, dropped = [], []
    for r in rows:
        if r["city"].strip().lower() not in VALLEY:
            dropped.append((r, "outside the valley"))
        elif CHAINS.search(r["name"]):
            dropped.append((r, "chain"))
        elif NOT_A_LEAD.search(r["name"]):
            dropped.append((r, "not a restaurant lead"))
        elif on_the_strip(r["address"]):
            dropped.append((r, "on the Strip"))
        elif r["name"].lower() in skip:
            dropped.append((r, "skipped by hand"))
        else:
            kept.append(r)

    # The same place found by two sources under slightly different names (rows are sorted hot first, so the hotter one stays).
    unique = []
    for r in kept:
        twin = next((u for u in unique if house(u["address"]) and house(u["address"]) == house(r["address"])
                     and u["city"] == r["city"] and same_place(u["name"], u["address"], r["name"], r["address"])), None)
        if twin:
            dropped.append((r, f"same place as {twin['name']}"))
        else:
            unique.append(r)

    with connect() as pg:
        crm = pg.execute("SELECT id, name, phone, address, zip FROM restaurants").fetchall()
        by_phone, by_street, by_name, no_address = {}, {}, {}, {}
        for rid, name, phone, address, zip_ in crm:
            by_name.setdefault(normalize_name(name), name)
            if match_phone(phone):
                by_phone[match_phone(phone)] = name
            if house(address):
                by_street.setdefault(street(address), []).append((name, address))
            else:
                no_address.setdefault(normalize_name(name), name)
        todo, look = [], []
        for r in unique:
            neighbors = by_street.get(street(r["address"]), []) if house(r["address"]) else []
            hit = by_phone.get(match_phone(r["phone"])) if match_phone(r["phone"]) else None
            hit = hit or next((n for n, a in neighbors if same_place(r["name"], r["address"], n, a)), None)
            # No street number on one side (announcements, some map rows): the same name is the best test there is.
            hit = hit or (no_address if house(r["address"]) else by_name).get(normalize_name(r["name"]))
            if not hit:
                look += [(r, n) for n, a in neighbors if house(a) == house(r["address"]) and name_score(r["name"], n) >= 0.35]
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
        if look:
            print("\nSame street number as a CRM restaurant with a slightly similar name (check these by eye):")
            for r, n in look:
                print(f"  {r['name'][:38]:38} {n}")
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
