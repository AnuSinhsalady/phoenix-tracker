import pytest

from phoenix_leads.config import CATEGORIES
from phoenix_leads.db import Budget, period_for
from phoenix_leads.export import COLUMNS, merge_rows
from phoenix_leads.geo import Cell
from phoenix_leads.merge import build_leads
from phoenix_leads.models import BudgetExhausted, Place
from phoenix_leads.sources.geoapify import GeoapifySource, credits_for, parse_feature
from phoenix_leads.sources.tomtom import TomTomSource, parse_result

from .fakes import FakeResponse, FakeSession

CELL = Cell(36.10, -115.16, 36.12, -115.14)
CAT = CATEGORIES["restaurants"]

GEO_FEATURE = {"type": "Feature", "geometry": {"type": "Point", "coordinates": [-115.1502, 36.1151]},
               "properties": {"name": "Lotus of Siam", "place_id": "51abc", "lat": 36.1151, "lon": -115.1502,
                              "housenumber": "620", "street": "East Flamingo Road", "city": "Las Vegas",
                              "state": "Nevada", "state_code": "NV", "postcode": "89119",
                              "address_line1": "Lotus of Siam", "address_line2": "620 East Flamingo Road, ...",
                              "categories": ["catering", "catering.restaurant"],
                              "datasource": {"sourcename": "openstreetmap",
                                             "raw": {"phone": "+1 702-735-3033", "cuisine": "thai",
                                                     "website": "https://lotusofsiamlv.com",
                                                     "opening_hours": "Mo-Su 11:00-22:00"}}}}

TT_RESULT = {"type": "POI", "id": "g6JbAAAA", "position": {"lat": 36.1152, "lon": -115.1501},
             "poi": {"name": "Lotus of Siam", "phone": "+1 702-735-3033", "url": "www.lotusofsiamlv.com",
                     "classifications": [{"code": "RESTAURANT",
                                          "names": [{"nameLocale": "en-US", "name": "thai"}]}]},
             "address": {"streetNumber": "620", "streetName": "E Flamingo Rd", "municipality": "Las Vegas",
                         "countrySubdivisionCode": "NV", "postalCode": "89119",
                         "freeformAddress": "620 E Flamingo Rd, Las Vegas, NV 89119"}}


# ---- Geoapify ----------------------------------------------------------
def test_geoapify_parse_reads_extra_fields():
    p = parse_feature(GEO_FEATURE)
    assert p.source_id == "51abc" and p.name == "Lotus of Siam"
    assert p.address == "620 East Flamingo Road"      # not the name repeated
    assert (p.city, p.state, p.zip) == ("Las Vegas", "NV", "89119")
    assert p.phone == "+1 702-735-3033" and p.website == "https://lotusofsiamlv.com"
    assert p.cuisine == "Thai" and p.hours == "Mo-Su 11:00-22:00"


def test_geoapify_credits():
    assert credits_for(0) == 1 and credits_for(20) == 1 and credits_for(21) == 2 and credits_for(500) == 25


def test_geoapify_request_and_paging(store):
    page1 = {"features": [dict(GEO_FEATURE, properties=dict(GEO_FEATURE["properties"], place_id=f"p{i}"))
                          for i in range(500)]}
    page2 = {"features": [GEO_FEATURE]}
    session = FakeSession([FakeResponse(200, page1), FakeResponse(200, page2)])
    budget = Budget(store)
    result = GeoapifySource("KEY", CAT, session=session, pause_s=0).search(CELL, budget)
    assert len(result.places) == 501 and not result.saturated
    params = session.calls[0]["params"]
    assert params["categories"] == "catering.restaurant,catering.fast_food"
    assert params["filter"] == "rect:-115.160000,36.100000,-115.140000,36.120000"   # lon,lat order
    assert params["limit"] == 500 and session.calls[1]["params"]["offset"] == 500
    assert store.usage(period_for("geoapify.credits"), "geoapify.credits") == 26   # 25 + 1


def test_geoapify_daily_guard(store):
    store.add_usage(period_for("geoapify.credits"), "geoapify.credits", 2790)
    session = FakeSession([])
    with pytest.raises(BudgetExhausted):
        GeoapifySource("KEY", CAT, session=session, pause_s=0).search(CELL, Budget(store))
    assert session.calls == []


# ---- TomTom ------------------------------------------------------------
def test_tomtom_parse():
    p = parse_result(TT_RESULT)
    assert p.source_id == "g6JbAAAA" and p.address == "620 E Flamingo Rd"
    assert p.phone == "+1 702-735-3033" and p.website == "http://www.lotusofsiamlv.com"
    assert p.cuisine == "Thai" and (p.state, p.zip) == ("NV", "89119")


def test_tomtom_request_shape_and_full_page_means_split(store):
    full = {"summary": {"totalResults": 100}, "results": [dict(TT_RESULT, id=f"t{i}") for i in range(100)]}
    session = FakeSession([FakeResponse(200, full)])
    result = TomTomSource("KEY", CAT, session=session, pause_s=0).search(CELL, Budget(store))
    call = session.calls[0]
    assert call["url"].endswith("/categorySearch/restaurant.json")
    p = call["params"]
    assert p["categorySet"] == "7315" and p["topLeft"] == "36.120000,-115.160000"
    assert p["btmRight"] == "36.100000,-115.140000" and p["limit"] == 100
    assert result.saturated and len(session.calls) == 1   # TomTom caps at 100: split, don't page
    assert store.usage(period_for("tomtom.search"), "tomtom.search") == 1


def test_tomtom_partial_page_is_complete(store):
    data = {"summary": {"totalResults": 2}, "results": [TT_RESULT, dict(TT_RESULT, id="t2")]}
    session = FakeSession([FakeResponse(200, data)])
    result = TomTomSource("KEY", CAT, session=session, pause_s=0).search(CELL, Budget(store))
    assert len(result.places) == 2 and not result.saturated


def test_geoapify_run_limit_counts_requests_not_credits(store):
    page = {"features": [GEO_FEATURE]}
    session = FakeSession([FakeResponse(200, page)])
    budget = Budget(store, max_requests=1)
    GeoapifySource("KEY", CAT, session=session, pause_s=0).search(CELL, budget)   # 25-credit page fits
    assert budget.used_this_run == 1


# ---- merging all of them -----------------------------------------------------
def test_free_sources_merge_without_google(store):
    for p in [
        parse_result(TT_RESULT),
        parse_feature(GEO_FEATURE),
        Place("osm", "node/111", "Lotus of Siam", 36.1151, -115.1501),
        Place("geoapify", "zz", "Late Night Pho", 36.2, -115.2),
    ]:
        store.upsert_place(p, "restaurants")
    store.commit()
    leads = {l.name: l for l in build_leads(store.places())}
    lotus = leads["Lotus of Siam"]
    assert lotus.found_on == "TomTom + Geoapify + OpenStreetMap"
    assert (lotus.tomtom_id, lotus.geoapify_id, lotus.osm_id) == ("g6JbAAAA", "51abc", "node/111")
    assert lotus.phone == "+1 702-735-3033"
    assert leads["Late Night Pho"].found_on == "Geoapify" and len(leads) == 2


def test_sheet_rows_match_on_tomtom_id():
    old = {c: "" for c in COLUMNS} | {"Name": "Lotus", "TomTom ID": "t1", "Status": "Won"}
    new = {c: "" for c in COLUMNS} | {"Name": "Lotus of Siam", "TomTom ID": "t1", "Geoapify ID": "g1",
                                      "Status": "New"}
    _, rows = merge_rows(COLUMNS, [old], [new])
    assert len(rows) == 1 and rows[0]["Status"] == "Won" and rows[0]["Geoapify ID"] == "g1"
