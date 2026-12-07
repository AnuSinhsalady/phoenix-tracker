import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from phoenix_leads.config import CATEGORIES
from phoenix_leads.db import Budget
from phoenix_leads.geo import Cell
from phoenix_leads.sources.apple_maps import AppleMapsSource, make_auth_token, parse_place

from .fakes import FakeResponse, FakeSession

PLACE = {
    "id": "I7A2B3C4D5",
    "name": "Lotus of Siam",
    "coordinate": {"latitude": 36.1151, "longitude": -115.1502},
    "formattedAddressLines": ["620 E Flamingo Rd", "Las Vegas, NV 89119", "United States"],
    "structuredAddress": {"administrativeArea": "Nevada", "administrativeAreaCode": "NV",
                          "locality": "Las Vegas", "postCode": "89119",
                          "fullThoroughfare": "620 E Flamingo Rd"},
    "country": "United States", "countryCode": "US",
    "poiCategory": "Restaurant",
}
CELL = Cell(36.10, -115.16, 36.12, -115.14)


@pytest.fixture
def key_pair(tmp_path):
    private = ec.generate_private_key(ec.SECP256R1())
    pem = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
    path = tmp_path / "AuthKey_TEST.p8"
    path.write_text(pem)
    return path, private.public_key()


def test_auth_token_claims(key_pair):
    path, public = key_pair
    token = make_auth_token("TEAM123456", "KEY1234567", path.read_text(), now=1_700_000_000)
    header = jwt.get_unverified_header(token)
    assert header["alg"] == "ES256" and header["kid"] == "KEY1234567"
    claims = jwt.decode(token, public, algorithms=["ES256"], options={"verify_exp": False})
    assert claims == {"iss": "TEAM123456", "iat": 1_700_000_000, "exp": 1_700_003_600, "scope": "server_api"}


def test_parse_place():
    p = parse_place(PLACE)
    assert p.source_id == "I7A2B3C4D5" and p.name == "Lotus of Siam"
    assert (p.address, p.city, p.state, p.zip) == ("620 E Flamingo Rd", "Las Vegas", "NV", "89119")
    assert p.phone == ""  # Apple's API has no phone numbers
    assert p.maps_url.startswith("https://maps.apple.com/?q=Lotus%20of%20Siam&ll=36.115100")


def test_place_without_id_gets_stable_id():
    a = parse_place({k: v for k, v in PLACE.items() if k != "id"})
    b = parse_place({k: v for k, v in PLACE.items() if k != "id"})
    assert a.source_id == b.source_id and a.source_id.startswith("noid-")


def test_search_gets_token_then_pages(key_pair, store):
    path, _ = key_pair
    session = FakeSession([
        FakeResponse(200, {"accessToken": "ACCESS", "expiresInSeconds": 1800}),
        FakeResponse(200, {"results": [PLACE], "paginationInfo": {"nextPageToken": "P2"}}),
        FakeResponse(200, {"results": [dict(PLACE, id="X2", name="Other")]}),
    ])
    src = AppleMapsSource("TEAM123456", "KEY1234567", path, CATEGORIES["restaurants"],
                          session=session, pause_s=0)
    budget = Budget(store)
    result = src.search(CELL, budget)
    assert [p.source_id for p in result.places] == ["I7A2B3C4D5", "X2"]
    assert not result.saturated
    token_call, first, second = session.calls
    assert token_call["url"].endswith("/v1/token")
    assert token_call["headers"]["Authorization"].startswith("Bearer ey")
    assert first["headers"]["Authorization"] == "Bearer ACCESS"
    params = first["params"]
    assert params["includePoiCategories"] == "Restaurant"
    assert params["searchRegion"] == "36.120000,-115.140000,36.100000,-115.160000"
    assert params["searchRegionPriority"] == "required"
    assert second["params"]["pageToken"] == "P2"
    assert budget.used_this_run == 3   # token + 2 search pages all count toward the daily quota


def test_more_pages_than_allowed_means_saturated(key_pair, store):
    path, _ = key_pair
    page = {"results": [PLACE], "paginationInfo": {"nextPageToken": "MORE"}}
    session = FakeSession([FakeResponse(200, {"accessToken": "A", "expiresInSeconds": 1800})]
                          + [FakeResponse(200, page) for _ in range(2)])
    src = AppleMapsSource("T", "K", path, CATEGORIES["restaurants"], session=session, max_pages=2, pause_s=0)
    assert src.search(CELL, Budget(store)).saturated


def test_expired_token_is_refreshed_once(key_pair, store):
    path, _ = key_pair
    session = FakeSession([
        FakeResponse(200, {"accessToken": "OLD", "expiresInSeconds": 1800}),
        FakeResponse(401, {"error": "expired"}),
        FakeResponse(200, {"accessToken": "NEW", "expiresInSeconds": 1800}),
        FakeResponse(200, {"results": [PLACE]}),
    ])
    src = AppleMapsSource("T", "K", path, CATEGORIES["restaurants"], session=session, pause_s=0)
    result = src.search(CELL, Budget(store))
    assert len(result.places) == 1
    assert session.calls[3]["headers"]["Authorization"] == "Bearer NEW"
