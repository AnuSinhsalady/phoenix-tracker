"""crm/sync_maps.py: only really new restaurants are added, and re-running adds nothing more."""
import sync_maps as sm


def _row(name, tt="", ga="", phone="", address="", zip_code="89101", **extra):
    row = {"Name": name, "TomTom ID": tt, "Geoapify ID": ga, "Phone": phone, "Address": address, "ZIP": zip_code,
           "Chain": "No", "Business Status": "", "Found On": "TomTom"}
    row.update(extra)
    return row


def test_known_ids_are_skipped_and_new_ones_added():
    rows = [_row("Old", tt="t1"), _row("Also Old", ga="g1"), _row("Brand New", tt="t2")]
    assert [r["Name"] for r in sm.plan_new(rows, {"t1"}, {"g1"}, [])] == ["Brand New"]


def test_rows_without_ids_are_not_added_again_on_every_run():
    # OpenStreetMap-only places have neither a TomTom nor a Geoapify ID: they used to be inserted on every run
    osm_only = _row("Tiny Osm Cafe", phone="(702) 111-2222", address="123 Main St")
    crm = [("Tiny Osm Cafe", "+1 702-111-2222", "123 Main St", "89101")]
    assert sm.plan_new([osm_only], set(), set(), crm) == []
    assert [r["Name"] for r in sm.plan_new([osm_only], set(), set(), [])] == ["Tiny Osm Cafe"]
    by_address = _row("Tiny OSM Cafe", address="123 Main Street")   # no phone, same street address and name
    assert sm.plan_new([by_address], set(), set(), crm) == []


def test_same_phone_but_a_different_restaurant_is_still_added():
    rows = [_row("Hash House A Go Go", tt="t9", phone="(866) 746-7671")]
    crm = [("Canteen Food Hall", "+1 866-746-7671", "", "89109")]     # a casino's shared number
    assert len(sm.plan_new(rows, set(), set(), crm)) == 1


def test_a_place_listed_twice_in_the_csv_is_added_once():
    rows = [_row("Dup Diner", phone="(702) 333-4444"), _row("Dup Diner", phone="(702) 333-4444")]
    assert len(sm.plan_new(rows, set(), set(), [])) == 1


def test_chains_closed_places_casinos_and_trucks_in_the_csv_are_skipped():
    rows = [_row("Taco Bell", tt="a", Chain="Yes"), _row("Gone Cafe", tt="b", **{"Business Status": "Closed Permanently"}),
            _row("Four Queens Hotel & Casino", tt="c"), _row("La Sabrosa Food Truck", tt="d"), _row("Fine Bistro", tt="e")]
    assert [r["Name"] for r in sm.plan_new(rows, set(), set(), [])] == ["Fine Bistro"]


def test_broken_characters_in_names_are_repaired():
    rows = [_row("Joaquina�s Kitchen", tt="z")]
    assert sm.plan_new(rows, set(), set(), [])[0]["Name"] == "Joaquina's Kitchen"


def test_docstring_has_no_doubled_venv_path():
    assert ".venv\\.venv" not in sm.__doc__
