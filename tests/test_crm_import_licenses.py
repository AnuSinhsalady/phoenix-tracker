"""crm/import_licenses.py: county list parsing, name tidying, license matching helpers, chain counting."""
import urllib.error
from datetime import date

import import_licenses as il


def test_county_line_with_numbers_in_the_name_and_a_suite():
    r = il.parse_county_line("1 Joe's 24 Hour Diner 123 Main St Ste 4 Las Vegas NV 89101 (702) 111-2222 "
                             "Food Services - Restaurants & Other")
    assert (r["name"], r["address"], r["city"], r["zip"], r["phone"]) == (
        "Joe's 24 Hour Diner", "123 Main St", "Las Vegas", "89101", "(702) 111-2222")


def test_county_line_city_cut_off_or_glued_and_plain_phone():
    r = il.parse_county_line("5 7 ELEVEN 3400 S Maryland Pkwy Ste 4 North Las VegNV 89032 702-111-2222 "
                             "Liquor - Restaurants - Supper Clubs")
    assert (r["name"], r["address"], r["city"], r["phone"]) == ("7 ELEVEN", "3400 S Maryland Pkwy", "North Las Vegas", "702-111-2222")
    r = il.parse_county_line("10 Sunbit 6750 Via Austi Pkwy Ste 300, 400, 40Las Vegas NV 89119 (424) 832-7181 "
                             "Food Services - Restaurants & Other")
    assert (r["name"], r["address"], r["city"]) == ("Sunbit", "6750 Via Austi Pkwy", "Las Vegas")


def test_county_line_direction_after_street_and_missing_phone_or_address():
    r = il.parse_county_line("6 DOWN 2 EARTH CUISINE LLC 6599 Las Vegas Blvd S B-209 Las Vegas NV 89119 (702) 2277393 "
                             "Food Services - Restaurants & Other")
    assert (r["name"], r["address"], r["phone"]) == ("DOWN 2 EARTH CUISINE LLC", "6599 Las Vegas Blvd S", "(702) 2277393")
    r = il.parse_county_line("7 Foo Cafe 4245 S Grand Canyon Dr Ste 122 Las Vegas NV 89147 Food Services - Restaurants & Other")
    assert (r["name"], r["address"], r["phone"]) == ("Foo Cafe", "4245 S Grand Canyon Dr", "")
    r = il.parse_county_line("8 Home Baker LLC (702) 555-0100 Food Services - Restaurants & Other")
    assert (r["name"], r["address"], r["city"]) == ("Home Baker LLC", "", "")


def test_county_line_street_type_cut_off_by_the_pdf():
    r = il.parse_county_line("9 Industry 13 Karaoke & Bar 5599 Spring Mountain RSte 500 Las Vegas NV 89146 (702) 111-2222 "
                             "Food Services - Restaurants & Other")
    assert (r["name"], r["address"], r["city"]) == ("Industry 13 Karaoke & Bar", "5599 Spring Mountain R", "Las Vegas")


def test_county_lines_that_are_not_restaurants_are_skipped():
    assert il.parse_county_line("3 Foo Cleaning 1 Main St Las Vegas NV 89101 (702) 111-2222 Wholesale Trade") is None
    assert il.parse_county_line("4 Mobile Taco 1 Main St Las Vegas NV 89101 (702) 111-2222 Food Services - Mobile Food Vendor") is None
    # 'Restaurant -' inside the NAME is not a category
    assert il.parse_county_line("12 Taste Restaurant - Bar 12 Oak St Henderson NV 89002 (702) 111-2222 Retail - Group 1") is None


def test_tidy_name():
    assert il.tidy_name("JOAQUINA�S KITCHEN") == "Joaquina's Kitchen"
    assert il.tidy_name("NENE'S MUNCHIES LLC") == "Nene's Munchies LLC"
    assert il.tidy_name("SMOKIN T'S BBQ & BAR") == "Smokin T's BBQ & Bar"
    assert il.tidy_name("7-ELEVEN") == "7-Eleven"
    assert il.tidy_name("Already Fine�") == "Already Fine"


def test_placeholder_phones_never_match():
    assert il.match_phone("(702) 000-0000") == "" and il.match_phone("(170) 227-2047") == ""
    assert il.match_phone("(702) 636-7111") == "7026367111" and il.match_phone(None) == ""


def test_food_trucks_casinos_and_carts_are_not_new_leads():
    for name in ("LA SABROSA FOODTRUCK", "Tacos Trucks LLC", "Pizza Trailer", "Palms Casinos", "Resorts World", "Hot Dog Cart"):
        assert il.NOT_A_RESTAURANT.search(name), name
    assert not il.NOT_A_RESTAURANT.search("Truckee Grill") and not il.NOT_A_RESTAURANT.search("Chef Million Thai Bistro")


def test_a_restaurant_on_three_map_sources_and_two_licenses_is_not_a_chain():
    places = [("Sushi Roku", s) for s in ("tomtom", "geoapify", "osm")] + [("Pizza Place", "tomtom")] * 5
    lic = [{"name": "SUSHI ROKU LLC", "phone": "(702) 636-7111", "address": "1 Main St", "zip": "89101", "no": "G1"},
           {"name": "SUSHI ROKU", "phone": "(702) 636-7111", "address": "1 Main St", "zip": "89101", "no": "G2"}] \
        + [{"name": "Burger Hut", "phone": "", "address": f"{n} Main St", "zip": "89101", "no": f"B{n}"} for n in range(1, 6)]
    chains = il.chain_names(places, lic)
    assert "sushi roku" not in chains
    assert "pizza place" in chains and "burger hut" in chains       # 5 real separate locations


def test_fetch_retries_timeouts_and_resets(monkeypatch):
    monkeypatch.setattr(il.time, "sleep", lambda s: None)
    attempts = []

    class Resp:
        def read(self):
            return b"ok"

    def fake_urlopen(req, timeout):
        attempts.append(1)
        if len(attempts) < 3:
            raise TimeoutError("slow")          # not a URLError: used to escape the retry loop
        return Resp()

    monkeypatch.setattr(il.urllib.request, "urlopen", fake_urlopen)
    assert il.fetch("http://x/y") == b"ok" and len(attempts) == 3
    monkeypatch.setattr(il.urllib.request, "urlopen", lambda req, timeout: (_ for _ in ()).throw(urllib.error.URLError("no")))
    try:
        il.fetch("http://x/y", tries=2)
        raise AssertionError("should have raised")
    except urllib.error.URLError:
        pass


def test_city_license_dates_are_months_and_never_in_the_future():
    starts = {74: 2025 * 12 + 7.6}
    d = il.city_date("G74-00001", starts)
    assert d == date(2025, 8, 1)
    assert il.city_date("G90-00001", starts) is None and il.city_date("garbage", starts) is None
    assert il.city_date("G74-99999", starts) > date(2030, 1, 1)                      # unclamped: far in the future
    assert il.city_date("G74-99999", starts, today=date(2026, 12, 10)) == date(2026, 12, 1)
