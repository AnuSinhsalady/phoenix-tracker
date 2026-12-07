from phoenix_leads.config import CATEGORIES
from phoenix_leads.db import Budget
from phoenix_leads.geo import Cell
from phoenix_leads.merge import build_leads
from phoenix_leads.models import Place
from phoenix_leads.sources.openstreetmap import OpenStreetMapSource, build_query, parse_element

from .fakes import FakeResponse, FakeSession

CELL = Cell(36.10, -115.16, 36.12, -115.14)
NODE = {"type": "node", "id": 111, "lat": 36.1151, "lon": -115.1502,
        "tags": {"amenity": "restaurant", "name": "Lotus of Siam", "cuisine": "thai;asian",
                 "addr:housenumber": "620", "addr:street": "East Flamingo Road", "addr:unit": "A",
                 "addr:city": "Las Vegas", "addr:state": "NV", "addr:postcode": "89119",
                 "phone": "+1 702-735-3033", "website": "https://lotusofsiamlv.com",
                 "opening_hours": "Mo-Su 11:00-22:00"}}
WAY = {"type": "way", "id": 222, "center": {"lat": 36.11, "lon": -115.15},
       "tags": {"amenity": "fast_food", "name": "Burger Spot"}}
UNNAMED = {"type": "node", "id": 333, "lat": 36.11, "lon": -115.15, "tags": {"amenity": "restaurant"}}


def test_query_covers_every_tag_for_nodes_and_ways():
    q = build_query(CELL, CATEGORIES["restaurants"].osm_tags)
    assert q.startswith("[out:json]") and q.rstrip().endswith("out center tags;")
    assert 'node["amenity"="restaurant"]["name"](36.100000,-115.160000,36.120000,-115.140000);' in q
    assert 'way["amenity"="fast_food"]["name"]' in q


def test_parse_node_and_way():
    p = parse_element(NODE)
    assert p.source_id == "node/111" and p.name == "Lotus of Siam"
    assert p.address == "620 East Flamingo Road #A" and p.zip == "89119"
    assert p.phone == "+1 702-735-3033" and p.cuisine == "Thai, Asian"
    assert p.maps_url == "https://www.openstreetmap.org/node/111"
    w = parse_element(WAY)
    assert (w.lat, w.lng) == (36.11, -115.15) and w.cuisine == "Fast Food"
    assert parse_element(UNNAMED) is None


def test_search_posts_query_with_user_agent(store):
    session = FakeSession([FakeResponse(200, {"elements": [NODE, WAY, UNNAMED]})])
    src = OpenStreetMapSource(CATEGORIES["restaurants"], session=session, pause_s=0)
    result = src.search(CELL, Budget(store))
    assert len(result.places) == 2 and not result.saturated
    call = session.calls[0]
    assert call["method"] == "POST" and "overpass" in call["url"]
    assert "phoenix-leads" in call["headers"]["User-Agent"]
    assert "out center tags" in call["data"]["data"]


def test_three_sources_merge_and_osm_fills_gaps(store):
    for p in [
        Place("google", "g1", "Lotus of Siam", 36.1150, -115.1500, zip="89119"),   # no phone (basic scan)
        Place("apple", "a1", "Lotus Of Siam", 36.1151, -115.1502),
        Place("osm", "node/111", "Lotus of Siam", 36.1151, -115.1501, phone="+1 702-735-3033",
              website="https://lotusofsiamlv.com", cuisine="Thai"),
        Place("osm", "node/999", "Tiny Taqueria", 36.2000, -115.2000, phone="(702) 555-0100"),
    ]:
        store.upsert_place(p, "restaurants")
    store.commit()
    leads = {l.name: l for l in build_leads(store.places())}
    lotus = leads["Lotus of Siam"]
    assert lotus.found_on == "Google + Apple + OpenStreetMap"
    assert lotus.phone == "+1 702-735-3033" and lotus.website == "https://lotusofsiamlv.com"
    assert (lotus.google_place_id, lotus.apple_place_id, lotus.osm_id) == ("g1", "a1", "node/111")
    assert leads["Tiny Taqueria"].found_on == "OpenStreetMap"
    assert len(leads) == 2


def test_busy_main_server_falls_back_to_mirror(store):
    session = FakeSession([FakeResponse(429, {}), FakeResponse(200, {"elements": [NODE]})])
    src = OpenStreetMapSource(CATEGORIES["restaurants"], session=session, pause_s=0, retry_wait_s=0)
    result = src.search(CELL, Budget(store))
    assert len(result.places) == 1
    assert "overpass-api.de" in session.calls[0]["url"] and "kumi" in session.calls[1]["url"]


def test_mirror_answering_with_a_web_page_is_skipped(store):
    class HtmlResponse(FakeResponse):
        def json(self):
            raise ValueError("not json")
    session = FakeSession([FakeResponse(502, {}), FakeResponse(502, {}),   # main server busy (2 tries)
                           HtmlResponse(200), FakeResponse(200, {"elements": [NODE]})])
    src = OpenStreetMapSource(CATEGORIES["restaurants"], session=session, pause_s=0, retry_wait_s=0)
    assert len(src.search(CELL, Budget(store)).places) == 1
    assert "private.coffee" in session.calls[-1]["url"]
