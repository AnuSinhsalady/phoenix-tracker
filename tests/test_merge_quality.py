"""Data-quality rules in merge.py: broken characters, phone/website formats, duplicates, chains, casinos, food trucks."""
from phoenix_leads.merge import (build_leads, clean_text, clean_website, format_phone, is_national_chain, name_score,
                                 street_key)
from phoenix_leads.models import Place


def _store_places(store, places):
    for p in places:
        store.upsert_place(p, "restaurants")
    store.commit()


def test_clean_text_repairs_broken_characters():
    assert clean_text("Joaquina�s Kitchen") == "Joaquina's Kitchen"          # U+FFFD where an apostrophe was
    assert clean_text("Cafe�") == "Cafe"
    assert clean_text("CafÃ© Rio") == "Café Rio"                     # UTF-8 read as Windows-1252
    assert clean_text("Mikeâ€™s Diner") == "Mike’s Diner"
    assert clean_text("Just Crack'N Seafood 'Äúboiled Out'Äù") == 'Just Crack\'N Seafood "boiled Out"'
    assert clean_text("Sushi  Roku ") == "Sushi Roku"
    for fine in ("Sánchez Tacos", "Phở 87", "Häagen-Dazs Shop", "CHĪ Asian Kitchen", "360° Gourmet Burrito", "¡viva!"):
        assert clean_text(fine) == fine       # real accents are never touched


def test_format_phone_unifies_odd_formats_only():
    assert format_phone("+17028683355") == "+1 702-868-3355"
    assert format_phone("+1-702-383-6909") == "+1 702-383-6909"
    assert format_phone("702.383.6909") == "+1 702-383-6909"
    assert format_phone("+1 702 388 2120") == "+1 702-388-2120"
    assert format_phone("+1 702-111-2222;+1 702-333-4444") == "+1 702-111-2222"      # OpenStreetMap lists several
    assert format_phone("(702) 735-3033") == "(702) 735-3033"                          # Google's format stays
    assert format_phone("+1 702-735-3033") == "+1 702-735-3033"                        # so does TomTom's
    assert format_phone("") == "" and format_phone("call us") == "call us"


def test_clean_website_adds_a_scheme():
    assert clean_website("www.IHOP.com") == "http://www.IHOP.com"
    assert clean_website("hellotokyolasvegas.com") == "http://hellotokyolasvegas.com"
    assert clean_website("https://a.com/x") == "https://a.com/x" and clean_website("") == ""


def test_lead_gets_clean_phone_website_and_name(store):
    _store_places(store, [Place("geoapify", "g1", "Mikeâ€™s Diner", 36.10, -115.10, zip="89101",
                                phone="+17028683355", website="mikes.com")])
    lead = build_leads(store.places())[0]
    assert (lead.name, lead.phone, lead.website) == ("Mike’s Diner", "+1 702-868-3355", "http://mikes.com")


def test_one_generic_word_does_not_make_two_places_the_same():
    assert name_score("Grill", "Smith's Grill") < 0.8
    assert name_score("Cafe", "Cafe Rio") < 0.8
    assert name_score("Tacos El Gordo", "Tacos El Gordo Las Vegas") >= 0.9      # a real extra word is still fine
    assert name_score("Lotus of Siam", "Lotus of Siam Restaurant") >= 0.9


def test_neighbouring_grill_and_smiths_grill_stay_two_leads(store):
    _store_places(store, [
        Place("tomtom", "t1", "Smith's Grill", 36.1000, -115.1700),
        Place("geoapify", "g1", "Grill", 36.1004, -115.1700),     # 45 m away, a different place
    ])
    assert len(build_leads(store.places())) == 2


def test_second_listing_of_a_place_is_folded_even_when_the_first_is_further_away(store):
    # TomTom pin; Geoapify lists the place twice: once 95 m from it, once 11 m from it. Both are the same restaurant.
    _store_places(store, [
        Place("tomtom", "t1", "Ristorante Italiano", 36.03199, -114.98367, phone="+1 702-841-5000"),
        Place("geoapify", "g1", "Ristorante Italiano", 36.0327667, -114.9838669, phone="(702) 841-5000"),
        Place("geoapify", "g2", "Ristorante Italiano", 36.0320784, -114.9837268),
    ])
    leads = build_leads(store.places())
    assert len(leads) == 1 and leads[0].found_on == "TomTom + Geoapify"


def test_same_source_twice_100m_apart_with_the_same_address_is_one_lead(store):
    _store_places(store, [
        Place("tomtom", "t1", "Biggies Sandwiches", 36.04454, -115.04800, address="237 N Stephanie St", phone="+1 702-848-6631"),
        Place("tomtom", "t2", "Biggies Sandwiches", 36.04433, -115.04925, address="237 N Stephanie St", phone="+1 702-848-6631"),
    ])
    assert len(build_leads(store.places())) == 1


def test_two_branches_sharing_a_phone_number_stay_separate(store):
    _store_places(store, [
        Place("tomtom", "t1", "Echo & Rig", 36.021437, -115.088178, address="2240 Village Walk Dr", phone="+1 725-258-3246"),
        Place("tomtom", "t2", "Echo & Rig", 36.0254, -115.0882, address="500 Other Rd", phone="+1 725-258-3246"),   # ~440 m
    ])
    assert len(build_leads(store.places())) == 2


def test_subset_name_with_same_phone_and_address_is_folded(store):
    _store_places(store, [
        Place("tomtom", "t1", "U Shabu", 36.125183, -115.221372, address="5845 W Spring Mountain Rd", phone="+1 702-476-4222"),
        Place("tomtom", "t2", "U Shabu Grill BBQ", 36.12486, -115.2212, address="5845 W Spring Mountain Rd", phone="+1 702-476-4222"),
    ])
    assert len(build_leads(store.places())) == 1


def test_casinos_and_food_trucks_are_not_leads(store):
    _store_places(store, [
        Place("tomtom", "t1", "Four Queens Hotel & Casino", 36.10, -115.10),
        Place("tomtom", "t2", "La Sabrosa Food Truck", 36.11, -115.10),
        Place("tomtom", "t3", "Street Tacos Foodtruck", 36.12, -115.10),
        Place("tomtom", "t4", "Thewashkids Ice Cream Truck", 36.13, -115.10),
        Place("tomtom", "t5", "Poolside Cabanas-Palms Casino Resort", 36.14, -115.10),
        Place("tomtom", "t6", "Lotus of Siam", 36.15, -115.10),
        Place("tomtom", "t7", "Truckee Grill", 36.16, -115.10),
    ])
    assert sorted(l.name for l in build_leads(store.places())) == ["Lotus of Siam", "Truckee Grill"]


def test_national_chains_are_flagged_without_a_brand_tag(store):
    assert is_national_chain("Taco Bell-Live Más Café") and is_national_chain("7-Eleven #35112")
    assert is_national_chain("McDonald's") and is_national_chain("Shake Shack Town Square")
    assert not is_national_chain("Tacos El Gordo") and not is_national_chain("Subwaylicious")
    _store_places(store, [Place("tomtom", "t1", "Taco Bell-Live Más Café", 36.10, -115.10),
                          Place("tomtom", "t2", "Tiny Local Diner", 36.20, -115.20)])
    assert {l.name: l.chain for l in build_leads(store.places())} == {"Taco Bell-Live Más Café": True, "Tiny Local Diner": False}


def test_street_key_ignores_directions_and_street_types():
    assert street_key({"address": "3327 Las Vegas Blvd S"}) == ("3327", "las")
    assert street_key({"address": "237 N Stephanie St"}) == ("237", "stephanie")
    assert street_key({"address": "Fremont Street Experience"}) is None
