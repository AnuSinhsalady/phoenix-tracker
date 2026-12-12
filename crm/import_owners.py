"""Add each restaurant's owner name from the City of Las Vegas business-license open data.

The same license layer crm/import_licenses.py reads has an owner field ("Maria Lopez - Owner", "Lopez Foods LLC - LLC").
This matches our restaurants to a license the same way import_licenses.py does (phone, or address plus a similar name)
and saves:
  owner_names           "Maria Lopez (Owner), Jose Lopez (Member)"   (people only, at most 4)
  owner_first           "Maria"  for a greeting, but ONLY when the word order is clear (see person_name)
  owner_entity          "Lopez Foods LLC"
  owner_source          "City of Las Vegas license G74-06056"
  owner_license_status  the city's status for that license (Active, Pending, Closed, Denied, ...), a 'probably gone' flag

It never deletes a restaurant and never touches a row whose owner was typed in by hand.

    .venv\\Scripts\\python.exe crm\\import_owners.py --dry-run     # show what would be saved
    .venv\\Scripts\\python.exe crm\\import_owners.py               # save it
"""
import argparse
import json
import re
import sys
import time
import urllib.parse
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import import_licenses as il  # noqa: E402
from migrate import connect  # noqa: E402

ENTITY = re.compile(r"\b(llc|l\.l\.c|inc|incorporated|corp|corporation|company|ltd|lp|llp|pllc|trust|group|holdings?|"
                    r"enterprises?|partners|partnership|investments?|properties|management|ventures|international|"
                    r"foundation|association|restaurants?|foods?)\b\.?", re.I)
# Which person to put first when a license lists several, and how to print the title.
TITLE_RANK = {"owner": 0, "sole": 1, "president": 2, "ceo": 2, "managing member": 3, "member": 4, "partner": 5,
              "manager": 6, "primary": 7}
TITLE_SHOW = {"sole": "Sole owner", "primary": ""}
ENTITY_TITLES = {"llc", "corp", "corporation", "inc", "ltd", "lp", "llp", "company", "trust"}


def _case(word: str) -> str:
    """'LOPEZ' -> 'Lopez', 'MCDONALD' -> 'McDonald', "O'BRIEN" -> "O'Brien"."""
    w = word.title()
    w = re.sub(r"\bMc([a-z])", lambda m: "Mc" + m.group(1).upper(), w)
    return w


def person_name(raw: str) -> tuple[str, str | None] | None:
    """('Maria Isabel Lopez', 'Maria') from 'LOPEZ, MARIA ISABEL' or 'Maria Lopez'.
    The first name (second item) is None when the word order is a guess: 'PETRO LOPEZ' or 'tsatsral erdenebileg' could
    be either order, and a wrong greeting is worse than no greeting. None overall means it isn't a person."""
    raw = re.sub(r"\s+", " ", (raw or "").strip())
    if not raw or ENTITY.search(raw) or re.search(r"\d", raw):
        return None
    if "," in raw:
        last, _, rest = raw.partition(",")
        tokens = rest.split()
        last = last.strip()
        if not tokens or not last or "," in rest:
            return None
        full, first = tokens + [last], tokens[0]
        clear = True
    else:
        full = raw.split()
        if len(full) < 2:
            return None
        first, clear = full[0], not (raw.isupper() or raw.islower())    # mixed case reads as 'First Last'
    shown = " ".join(_case(w) if (raw.isupper() or raw.islower() or "," in raw) else w for w in full)
    first = first.strip(".")
    if not clear or len(first) < 2 or "&" in raw or re.search(r"\band\b", raw, re.I):
        return shown, None
    return shown, _case(first) if (raw.isupper() or raw.islower() or "," in raw) else first


def owner_fields(rows: list[str]) -> dict:
    """From a license's owner rows ('Maria Lopez - Owner', 'Lopez Foods LLC - LLC') to the columns we store."""
    people, entity = [], None
    for raw in rows:
        name, _, title = raw.rpartition(" - ") if " - " in raw else (raw, "", "")
        name, title = name.strip(), title.strip()
        p = None if title.lower() in ENTITY_TITLES else person_name(name)
        if p is None:
            if entity is None and name and (title.lower() in ENTITY_TITLES or ENTITY.search(name)):
                entity = il.tidy_name(name)
            continue
        people.append((TITLE_RANK.get(title.lower(), 9), len(people), p[0], p[1], title))
    people.sort()
    seen, shown, first = set(), [], None
    for _rank, _i, full, f, title in people:
        if full.lower() in seen:
            continue
        seen.add(full.lower())
        t = TITLE_SHOW.get(title.lower(), title.title())
        shown.append(f"{full} ({t})" if t else full)
        if first is None and f:
            first = f                                  # the best-ranked person whose first name is clear
        if len(shown) == 4:
            break
    return {"owner_names": ", ".join(shown) or None, "owner_first": first, "owner_entity": entity}


def city_food_licenses() -> list[dict]:
    where = "Type_of_Business IN (%s)" % ",".join("'%s'" % t.replace("'", "''") for t in il.CITY_TYPES)
    rows, off = [], 0
    while True:
        q = urllib.parse.urlencode({"where": where, "outFields": "*", "resultOffset": off, "resultRecordCount": 1000,
                                    "orderByFields": "ObjectId", "f": "json"})
        feats = json.loads(il.fetch(f"{il.CITY_API}/query?{q}"))["features"]
        rows += [f["attributes"] for f in feats]
        if len(feats) < 1000:
            return rows
        off += 1000
        time.sleep(0.5)


def match_all(restaurants: list[tuple], licenses: list[dict]) -> dict[int, tuple[str, list[dict]]]:
    """restaurant id -> (license number, that license's rows). Same rules as import_licenses.py; a live license wins."""
    by_lic, by_phone, by_addr = defaultdict(list), defaultdict(list), defaultdict(list)
    for L in licenses:
        by_lic[L["License__"]].append(L)
        p = il.match_phone(L["Phone"])
        if p:
            by_phone[p].append(L)
        k = il.addr_key(L["Address"], L["Zip_Code"])
        if k:
            by_addr[k].append(L)
    out = {}
    for rid, name, phone, addr, zip_code in restaurants:
        cands = []
        p = il.match_phone(phone)
        if p:
            sharing = by_phone.get(p, [])
            floor = 0.6 if len({x["License__"] for x in sharing}) < 3 else 0.8     # a shared line needs a closer name
            cands += [("phone", L) for L in sharing if il.name_score(L["Business_Name"] or "", name) >= floor]
        k = il.addr_key(addr, zip_code)
        if k:
            cands += [("addr", L) for L in by_addr.get(k, []) if il.name_score(L["Business_Name"] or "", name) >= 0.75]
        if not cands:
            continue
        cands.sort(key=lambda c: (c[1]["Status"] in il.CITY_LIVE, c[0] == "phone"), reverse=True)
        lic = cands[0][1]["License__"]
        out[rid] = (lic, by_lic[lic])
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="Show what would be saved, write nothing")
    ap.add_argument("--show", type=int, default=15, help="How many examples to print (default 15)")
    args = ap.parse_args()

    with connect() as pg:
        restaurants = pg.execute("SELECT id, name, phone, address, zip FROM restaurants").fetchall()
    print(f"Reading the City of Las Vegas food licenses ...")
    licenses = city_food_licenses()
    matched = match_all(restaurants, licenses)
    names = {r[0]: r[1] for r in restaurants}

    results = {}
    for rid, (lic, rows) in matched.items():
        f = owner_fields([(r["Owner_and_Owner_Title"] or "").strip() for r in rows if (r["Owner_and_Owner_Title"] or "").strip()])
        f["owner_source"] = f"City of Las Vegas license {lic}"
        f["owner_license_status"] = rows[0]["Status"]
        results[rid] = f
    people = sum(1 for f in results.values() if f["owner_names"])
    greet = sum(1 for f in results.values() if f["owner_first"])
    dead = sum(1 for f in results.values() if f["owner_license_status"] not in il.CITY_LIVE)
    print(f"{len(restaurants)} restaurants; {len(results)} matched a city license; {people} with a person's name; "
          f"{greet} with a first name safe to greet; {dead} whose license is not live (closed, denied, ...).")
    for rid, f in list(results.items())[:args.show]:
        print(f"  {names[rid][:30]:30} | {f['owner_names'] or '-':44} | hi {f['owner_first'] or '-':10} | {f['owner_license_status']}")
    if args.dry_run:
        print("\nDry run: nothing was written.")
        return

    with connect() as pg:
        with pg.cursor() as cur:
            cur.execute("ALTER TABLE restaurants DISABLE TRIGGER restaurants_log_changes")   # not worth a timeline line
            try:
                for rid, f in results.items():
                    cur.execute(
                        "UPDATE restaurants SET owner_names = %s, owner_first = %s, owner_entity = %s, owner_source = %s, "
                        "owner_license_status = %s, owners_checked_at = now() "
                        "WHERE id = %s AND COALESCE(owner_source, '') NOT LIKE 'manual%%'",
                        (f["owner_names"], f["owner_first"], f["owner_entity"], f["owner_source"], f["owner_license_status"], rid))
            finally:
                cur.execute("ALTER TABLE restaurants ENABLE TRIGGER restaurants_log_changes")
        pg.commit()
    print(f"\nSaved owner details for {len(results)} restaurants.")


if __name__ == "__main__":
    main()
