"""What every data source provides, plus a small retrying HTTP helper."""
from __future__ import annotations

import time
from typing import Protocol

import requests

from ..db import Budget
from ..geo import Cell
from ..models import SearchResult, SourceError


class Source(Protocol):
    name: str
    start_cell_m: float     # size of the first grid cells
    min_cell_m: float       # never split cells smaller than this

    def search(self, cell: Cell, budget: Budget) -> SearchResult:
        """Find places in `cell`. `saturated` means the result cap was hit."""

    def dense_search(self, cell: Cell, budget: Budget) -> SearchResult | None:
        """Extra search for a saturated cell that is already as small as allowed (or None)."""


RETRY_STATUSES = {500, 502, 503, 504}


def send(session: requests.Session, method: str, url: str, *, tries: int = 4, **kwargs) -> requests.Response:
    """Send a request, retrying network errors and 5xx responses with backoff."""
    delay = 1.0
    last_exc: Exception | None = None
    for attempt in range(tries):
        try:
            resp = session.request(method, url, timeout=30, **kwargs)
        except requests.RequestException as exc:  # network trouble
            last_exc = exc
        else:
            if resp.status_code not in RETRY_STATUSES:
                return resp
            last_exc = SourceError(f"HTTP {resp.status_code} from {url}: {resp.text[:300]}")
        if attempt < tries - 1:
            time.sleep(delay)
            delay *= 2
    raise SourceError(f"giving up after {tries} tries: {last_exc}")
