import pytest

from phoenix_leads.config import CATEGORIES
from phoenix_leads.db import Budget
from phoenix_leads.geo import Cell
from phoenix_leads.models import BudgetExhausted, SourceError
from phoenix_leads.sources.google_places import GooglePlacesSource, field_mask, parse_place

from .fakes import FakeResponse, FakeSession

SAMPLE = {
    "id": "ChIJabc123",
    "displayName": {"text": "Lotus of Siam", "languageCode": "en"},
    "formattedAddress": "620 E Flamingo Rd #A, Las Vegas, NV 89119, USA",
    "location": {"latitude": 36.1150, "longitude": -115.1500},
    "types": ["thai_restaurant", "restaurant", "food"],
    "primaryType": "thai_restaurant",
    "businessStatus": "OPERATIONAL",
    "googleMapsUri": "https://maps.google.com/?cid=1",
    "nationalPhoneNumber": "(702) 735-3033",
    "websiteUri": "https://example.com/",
    "rating": 4.5,
    "userRatingCount": 5000,
    "priceLevel": "PRICE_LEVEL_MODERATE",
    "regularOpeningHours": {"weekdayDescriptions": ["Monday: 11:00 AM - 10:00 PM", "Tuesday: Closed"]},
}

CELL = Cell(36.10, -115.16, 36.12, -115.14)


def make(mode="full", responses=()):
    session = FakeSession(list(responses))
    return GooglePlacesSource("KEY", CATEGORIES["restaurants"], mode=mode, session=session, pause_s=0), session


def test_parse_place_full():
    p = parse_place(SAMPLE)
    assert p.name == "Lotus of Siam"
    assert (p.address, p.city, p.state, p.zip) == ("620 E Flamingo Rd #A", "Las Vegas", "NV", "89119")
    assert p.phone == "(702) 735-3033"
    assert p.price_level == "$$"
    assert p.cuisine == "Thai Restaurant"
    assert p.business_status == "Operational"
    assert p.hours == "Monday: 11:00 AM - 10:00 PM; Tuesday: Closed"


def test_field_masks_pick_the_right_tier():
    basic = field_mask("basic")
    assert "places.displayName" in basic and "Phone" not in basic and "rating" not in basic
    full = field_mask("full")
    assert "places.nationalPhoneNumber" in full and "places.websiteUri" in full
    assert field_mask("full", with_page_token=True).endswith(",nextPageToken")


def test_nearby_request_shape_and_billing(store):
    src, session = make(responses=[FakeResponse(200, {"places": [SAMPLE]})])
    budget = Budget(store)
    result = src.search(CELL, budget)
    call = session.calls[0]
    assert call["url"].endswith("places:searchNearby")
    assert call["headers"]["X-Goog-Api-Key"] == "KEY"
    assert call["headers"]["X-Goog-FieldMask"] == field_mask("full")
    body = call["json"]
    assert body["includedTypes"] == ["restaurant"] and body["maxResultCount"] == 20
    circle = body["locationRestriction"]["circle"]
    assert circle["radius"] >= CELL.radius_m() - 0.1
    assert len(result.places) == 1 and not result.saturated
    assert budget.used_this_run == 1
    assert budget.remaining("google.nearby.enterprise") == 949


def test_basic_mode_bills_pro():
    src, _ = make(mode="basic")
    assert src.nearby_sku == "google.nearby.pro" and src.text_sku == "google.text.pro"


def test_twenty_results_means_saturated(store):
    places = [dict(SAMPLE, id=f"id{i}") for i in range(20)]
    src, _ = make(responses=[FakeResponse(200, {"places": places})])
    assert src.search(CELL, Budget(store)).saturated


def test_text_search_pages_until_no_token(store):
    page1 = {"places": [dict(SAMPLE, id=f"a{i}") for i in range(20)], "nextPageToken": "T1"}
    page2 = {"places": [dict(SAMPLE, id=f"b{i}") for i in range(5)]}
    src, session = make(responses=[FakeResponse(200, page1), FakeResponse(200, page2)])
    result = src.dense_search(CELL, Budget(store))
    assert len(result.places) == 25 and not result.saturated and result.requests == 2
    assert session.calls[1]["json"]["pageToken"] == "T1"
    rect = session.calls[0]["json"]["locationRestriction"]["rectangle"]
    assert rect["low"] == {"latitude": CELL.south, "longitude": CELL.west}


def test_free_tier_guard_blocks_before_request(store):
    from phoenix_leads.db import period_for
    store.add_usage(period_for("google.nearby.enterprise"), "google.nearby.enterprise", 950)
    src, session = make(responses=[])
    with pytest.raises(BudgetExhausted):
        src.search(CELL, Budget(store))
    assert session.calls == []   # no request was sent


def test_allow_paid_skips_guard(store):
    from phoenix_leads.db import period_for
    store.add_usage(period_for("google.nearby.enterprise"), "google.nearby.enterprise", 950)
    src, _ = make(responses=[FakeResponse(200, {"places": []})])
    src.search(CELL, Budget(store, allow_paid=True))


def test_429_stops_politely_and_403_is_an_error(store):
    src, _ = make(responses=[FakeResponse(429, {"error": {"status": "RESOURCE_EXHAUSTED"}})])
    with pytest.raises(BudgetExhausted):
        src.search(CELL, Budget(store))
    src, _ = make(responses=[FakeResponse(403, {"error": {"message": "API not enabled"}})])
    with pytest.raises(SourceError, match="403"):
        src.search(CELL, Budget(store))
