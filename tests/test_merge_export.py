import csv

from phoenix_leads.export import COLUMNS, merge_rows, rows_from_table, write_csv
from phoenix_leads.merge import build_leads, is_same_place, name_score, normalize_name
from phoenix_leads.models import Place


def test_normalize_and_score():
    assert normalize_name("The Peppermill Restaurant & Fireside Lounge") == "peppermill fireside lounge"
    assert name_score("Hash House A Go Go", "Hash House A Go Go - Las Vegas") >= 0.9
    assert name_score("In-N-Out Burger", "In N Out Burger") == 1.0
    assert name_score("Joe's Tacos", "Golden Dragon") < 0.5


def test_same_place_needs_close_and_similar():
    assert is_same_place("Lotus of Siam", 36.1150, -115.1500, "Lotus Of Siam", 36.1152, -115.1501) > 0
    # same name, 2 km apart: two different branches
    assert is_same_place("Starbucks", 36.10, -115.15, "Starbucks", 36.12, -115.15) == 0
    # next door but different names
    assert is_same_place("Joe's Tacos", 36.1150, -115.1500, "Golden Dragon", 36.1150, -115.1501) == 0


def _store_places(store, places):
    for p in places:
        store.upsert_place(p, "restaurants")
    store.commit()


def test_build_leads_pairs_google_and_apple(store):
    _store_places(store, [
        Place("google", "g1", "Lotus of Siam", 36.1150, -115.1500, phone="(702) 735-3033", zip="89119",
              business_status="Operational"),
        Place("google", "g2", "Old Diner", 36.1300, -115.1600, business_status="Closed Permanently"),
        Place("apple", "a1", "Lotus Of Siam", 36.1151, -115.1502, zip="89119",
              maps_url="https://maps.apple.com/?q=x"),
        Place("apple", "a2", "Only On Apple Cafe", 36.1400, -115.1700),
    ])
    leads = build_leads(store.places())
    by_name = {l.name: l for l in leads}
    assert set(by_name) == {"Lotus of Siam", "Only On Apple Cafe"}   # closed place dropped
    lotus = by_name["Lotus of Siam"]
    assert lotus.found_on == "Google + Apple"
    assert lotus.phone == "(702) 735-3033" and lotus.apple_place_id == "a1"
    assert by_name["Only On Apple Cafe"].found_on == "Apple"
    assert len(build_leads(store.places(), include_closed=True)) == 3


def test_later_basic_scan_does_not_erase_phone(store):
    _store_places(store, [Place("google", "g1", "Lotus", 36.1, -115.1, phone="(702) 111-2222")])
    _store_places(store, [Place("google", "g1", "Lotus", 36.1, -115.1)])   # no phone this time
    assert store.places()[0]["phone"] == "(702) 111-2222"


def _row(gid="", aid="", name="X", phone=""):
    row = {c: "" for c in COLUMNS}
    row.update({"Name": name, "Phone": phone, "Status": "New",
                "Google Place ID": gid, "Apple Place ID": aid, "First Seen": "2026-12-07"})
    return row


def test_merge_keeps_sales_work_and_appends_new():
    existing_header = COLUMNS + ["Owner Name"]
    existing = [
        dict(_row(gid="g1", name="Lotus"), Status="Demo Booked", Notes="call Tue", **{"Owner Name": "Sam"}),
        dict(_row(name="Walk-in lead typed by hand"), Status="Contacted"),
        dict(_row(aid="a9", name="Apple only spot"), Notes="keep me"),
    ]
    new = [
        _row(gid="g1", name="Lotus of Siam", phone="(702) 735-3033"),
        _row(gid="g7", aid="a9", name="Apple only spot"),   # now also found on Google
        _row(gid="g2", name="Brand New Place"),
    ]
    header, rows = merge_rows(existing_header, existing, new)
    assert header[-1] == "Owner Name"
    assert len(rows) == 4
    assert rows[0]["Name"] == "Lotus of Siam" and rows[0]["Phone"] == "(702) 735-3033"
    assert rows[0]["Status"] == "Demo Booked" and rows[0]["Notes"] == "call Tue" and rows[0]["Owner Name"] == "Sam"
    assert rows[1]["Name"] == "Walk-in lead typed by hand" and rows[1]["Status"] == "Contacted"
    assert rows[2]["Google Place ID"] == "g7" and rows[2]["Notes"] == "keep me"
    assert rows[3]["Name"] == "Brand New Place" and rows[3]["Status"] == "New"


def test_csv_round_trip_preserves_edits(store, tmp_path):
    _store_places(store, [Place("google", "g1", "Lotus", 36.1, -115.1, phone="1")])
    path = tmp_path / "leads.csv"
    write_csv(build_leads(store.places()), path)
    with path.open(newline="", encoding="utf-8-sig") as f:
        header, rows = rows_from_table(list(csv.reader(f)))
    assert header == COLUMNS and rows[0]["Status"] == "New"
    rows[0]["Status"] = "Won"
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=header)
        w.writeheader()
        w.writerows(rows)
    write_csv(build_leads(store.places()), path)   # export again
    with path.open(newline="", encoding="utf-8-sig") as f:
        _, rows = rows_from_table(list(csv.reader(f)))
    assert len(rows) == 1 and rows[0]["Status"] == "Won"


def test_wrong_state_zip_is_dropped(store):
    _store_places(store, [
        Place("tomtom", "t1", "Carpaccio", 36.10, -115.17, state="NV", zip="33154"),   # Miami ZIP
        Place("tomtom", "t2", "Lotus", 36.11, -115.15, state="NV", zip="89119"),
    ])
    assert [l.name for l in build_leads(store.places())] == ["Lotus"]


def test_same_source_listing_a_place_twice_is_folded(store):
    _store_places(store, [
        Place("tomtom", "t1", "Dunkin'", 36.1000, -115.1700),
        Place("geoapify", "g1", "Dunkin'", 36.1000, -115.1701),
        Place("geoapify", "g2", "Dunkin'", 36.1001, -115.1700),   # OpenStreetMap duplicate, ~11 m away
        Place("geoapify", "g3", "Dunkin'", 36.1200, -115.1700),   # another branch 2 km away
    ])
    leads = build_leads(store.places())
    assert len(leads) == 2 and sorted(l.found_on for l in leads) == ["Geoapify", "TomTom + Geoapify"]


def test_chains_are_flagged_by_brand_or_repeat_name(store):
    import json as _json
    branded = Place("tomtom", "t1", "Olive Garden", 36.10, -115.10,
                    raw={"poi": {"name": "Olive Garden", "brands": [{"name": "Olive Garden"}]}})
    repeats = [Place("tomtom", f"r{i}", "Roberto's Taco Shop", 36.10 + i * 0.05, -115.20) for i in range(5)]
    indie = Place("tomtom", "i1", "Luv-It Frozen Custard", 36.1515, -115.1516)
    two_spot = [Place("tomtom", f"d{i}", "Tiny Local Diner", 36.20 + i * 0.05, -115.30) for i in range(4)]
    _store_places(store, [branded, *repeats, indie, *two_spot])
    leads = build_leads(store.places())
    chain = {l.name: l.chain for l in leads}
    assert chain["Olive Garden"] and chain["Roberto's Taco Shop"]
    assert not chain["Luv-It Frozen Custard"] and not chain["Tiny Local Diner"]   # 4 spots = still a local group


def test_chapels_banquet_halls_and_event_planners_are_dropped(store):
    banquet = {"poi": {"categorySet": [{"id": 7315146}]}}
    _store_places(store, [
        Place("tomtom", "t1", "Little Chapel on the Corner", 36.10, -115.10),
        Place("tomtom", "t2", "Sktch Events", 36.11, -115.10),
        Place("tomtom", "t3", "Number One Escape Room", 36.12, -115.10, raw=banquet),   # banquet category only
        Place("tomtom", "t4", "Imperio", 36.13, -115.10, raw=banquet),
        Place("geoapify", "g4", "Imperio", 36.13, -115.1001),   # also a restaurant on OpenStreetMap: keep
        Place("tomtom", "t5", "Albo Pizza", 36.14, -115.10, raw={"poi": {"categorySet": [{"id": 7315025}]}}),
    ])
    assert sorted(l.name for l in build_leads(store.places())) == ["Albo Pizza", "Imperio"]


def test_same_name_and_phone_merge_even_when_pins_are_apart(store):
    _store_places(store, [
        Place("tomtom", "t1", "McCall's Heartland Grill", 36.1470, -115.1560, phone="+1 702-380-7790"),
        Place("geoapify", "g1", "McCall’s Heartland Grill", 36.1486, -115.1555, phone="(702) 380-7790"),  # ~180 m
        Place("geoapify", "g2", "McCall's Heartland Grill", 36.1520, -115.1555, phone="(702) 380-7790"),  # ~560 m
    ])
    assert sorted(l.found_on for l in build_leads(store.places())) == ["Geoapify", "TomTom + Geoapify"]
