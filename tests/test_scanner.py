from phoenix_leads.config import AREAS, CATEGORIES
from phoenix_leads.db import Budget
from phoenix_leads.merge import build_leads
from phoenix_leads.scanner import run_scan
from phoenix_leads.sources.mock import MockSource

AREA = AREAS["strip-downtown"]
CAT = CATEGORIES["restaurants"]


def quiet(_):
    pass


def test_full_sweep_finds_every_place(store):
    src = MockSource(AREA, count=400, seed=1)
    report = run_scan(store, src, AREA, CAT, "full", Budget(store), log=quiet)
    assert report.finished
    assert report.cells_split > 0          # dense clusters forced splitting
    stored = {r["source_id"] for r in store.places()}
    expected = {p.source_id for p in src.places}
    missing = expected - stored
    # Only places in a block that is still full at the smallest size (capped) may be missed.
    if report.cells_capped == 0:
        assert not missing
    else:
        assert len(missing) < 0.05 * len(expected)


def test_stops_at_request_limit_and_resumes_without_repeating(store):
    src = MockSource(AREA, count=400, seed=2)
    first = run_scan(store, src, AREA, CAT, "full", Budget(store, max_requests=5), log=quiet)
    assert not first.finished and "limit of 5" in first.stopped_reason
    assert first.requests <= 5
    second = run_scan(store, src, AREA, CAT, "full", Budget(store), log=quiet)
    assert second.finished
    assert first.cells_searched + second.cells_searched == \
        store.conn.execute("SELECT COUNT(*) FROM cells WHERE status != 'pending'").fetchone()[0]
    expected = {p.source_id for p in src.places}
    assert len({r["source_id"] for r in store.places()} & expected) >= 0.95 * len(expected)


def test_finished_sweep_makes_no_more_requests(store):
    src = MockSource(AREA, count=100, seed=3)
    run_scan(store, src, AREA, CAT, "full", Budget(store), log=quiet)
    again = run_scan(store, src, AREA, CAT, "full", Budget(store), log=quiet)
    assert again.finished and again.requests == 0 and again.cells_searched == 0


def test_mock_rows_are_labelled_sample(store):
    src = MockSource(AREA, count=30, seed=4)
    run_scan(store, src, AREA, CAT, "full", Budget(store), log=quiet)
    leads = build_leads(store.places())
    assert leads and all(l.found_on == "SAMPLE" and l.name.startswith("SAMPLE") for l in leads)


def test_impossibly_dense_spot_is_marked_capped_and_sweep_still_ends(store):
    # 300 places in one spot about 1 m across: no block size can separate them.
    src = MockSource(AREA, count=900, seed=5, dense_spots=1, spread_deg=0.00001)
    report = run_scan(store, src, AREA, CAT, "full", Budget(store), log=quiet)
    assert report.finished and report.cells_capped >= 1
