"""Writes leads to CSV and Google Sheets without wiping the sales team's notes.

Re-running an export updates the data columns of rows already in the sheet,
appends new restaurants at the bottom, and never touches Status / Assigned To /
Last Contact / Next Step / Notes, extra columns the team added, or rows the team
typed in by hand. Rows are matched by any source's place ID.
"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Callable

from .merge import Lead

SALES_COLUMNS = ["Status", "Assigned To", "Last Contact", "Next Step", "Notes"]
COLUMNS = [
    "Name", "Phone", "Cuisine", "Address", "City", "ZIP", "Website", "Rating", "Reviews", "Price",
    *SALES_COLUMNS,
    "Chain", "Business Status", "Hours", "Google Maps", "Apple Maps", "OpenStreetMap", "Found On",
    "Google Place ID", "Apple Place ID", "OSM ID", "Geoapify ID", "TomTom ID", "First Seen", "Last Updated",
]
STATUS_OPTIONS = ["New", "Contacted", "Interested", "Demo Booked", "Won", "Lost", "Not a Fit"]
_KEEP_FROM_SHEET = set(SALES_COLUMNS) | {"First Seen"}


def lead_to_row(lead: Lead) -> dict:
    return {
        "Name": lead.name,
        "Phone": lead.phone,
        "Cuisine": lead.cuisine,
        "Address": lead.address,
        "City": lead.city,
        "ZIP": lead.zip,
        "Website": lead.website,
        "Rating": lead.rating if lead.rating is not None else "",
        "Reviews": lead.rating_count if lead.rating_count is not None else "",
        "Price": lead.price_level,
        "Status": "New",
        "Assigned To": "",
        "Last Contact": "",
        "Next Step": "",
        "Notes": "",
        "Chain": "Yes" if lead.chain else "No",
        "Business Status": lead.business_status,
        "Hours": lead.hours,
        "Google Maps": lead.google_maps_url,
        "Apple Maps": lead.apple_maps_url,
        "OpenStreetMap": lead.osm_url,
        "Found On": lead.found_on,
        "Google Place ID": lead.google_place_id,
        "Apple Place ID": lead.apple_place_id,
        "OSM ID": lead.osm_id,
        "Geoapify ID": lead.geoapify_id,
        "TomTom ID": lead.tomtom_id,
        "First Seen": lead.first_seen,
        "Last Updated": lead.last_updated,
    }


def rows_from_table(values: list[list[str]]) -> tuple[list[str], list[dict]]:
    """Header + list of row dicts from a 2-D table (first row is the header)."""
    if not values:
        return [], []
    header = [h.strip() for h in values[0]]
    rows = []
    for raw in values[1:]:
        if not any(str(v).strip() for v in raw):
            continue
        rows.append({h: (raw[i] if i < len(raw) else "") for i, h in enumerate(header) if h})
    return header, rows


def merge_rows(existing_header: list[str], existing: list[dict], new_rows: list[dict]) -> tuple[list[str], list[dict]]:
    """Update existing rows in place, append new ones, keep sales columns and extra columns."""
    header = list(COLUMNS) + [h for h in existing_header if h and h not in COLUMNS]
    out = [dict(r) for r in existing]
    id_columns = ["Google Place ID", "TomTom ID", "Geoapify ID", "Apple Place ID", "OSM ID"]
    index = {col: {r.get(col): i for i, r in enumerate(out) if r.get(col)} for col in id_columns}
    used: set[int] = set()
    for row in new_rows:
        idx = None
        for col in id_columns:   # match on any ID the row and the sheet share
            if row.get(col) and row[col] in index[col]:
                idx = index[col][row[col]]
                break
        if idx is not None and idx not in used:
            used.add(idx)
            target = out[idx]
            for col, value in row.items():
                if col in _KEEP_FROM_SHEET and str(target.get(col, "")).strip():
                    continue
                target[col] = value
        else:
            out.append(dict(row))
    return header, out


def to_table(header: list[str], rows: list[dict]) -> list[list]:
    return [header] + [[row.get(h, "") for h in header] for row in rows]


# ---- CSV ---------------------------------------------------------------
def write_csv(leads: list[Lead], path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing_header: list[str] = []
    existing: list[dict] = []
    if path.exists():
        with path.open(newline="", encoding="utf-8-sig") as f:
            existing_header, existing = rows_from_table(list(csv.reader(f)))
    header, rows = merge_rows(existing_header, existing, [lead_to_row(l) for l in leads])
    with path.open("w", newline="", encoding="utf-8-sig") as f:   # utf-8-sig opens cleanly in Excel
        csv.writer(f).writerows(to_table(header, rows))
    return len(rows)


# ---- Google Sheets -------------------------------------------------------
def push_to_sheet(leads: list[Lead], sheet_id: str, creds_path: Path, tab: str = "Leads",
                  log: Callable[[str], None] = print) -> int:
    import gspread  # imported here so CSV-only use doesn't need it configured

    gc = gspread.service_account(filename=str(creds_path))
    sh = gc.open_by_key(sheet_id)
    try:
        ws = sh.worksheet(tab)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title=tab, rows=100, cols=len(COLUMNS))
        log(f"created tab '{tab}'")

    existing_header, existing = rows_from_table(ws.get_all_values())
    header, rows = merge_rows(existing_header, existing, [lead_to_row(l) for l in leads])
    table = to_table(header, rows)
    for r in table[1:]:   # sheets returns text; store ratings/review counts as numbers again
        for col in ("Rating", "Reviews"):
            i = header.index(col)
            if isinstance(r[i], str) and r[i]:
                try:
                    r[i] = float(r[i]) if col == "Rating" else int(float(r[i]))
                except ValueError:
                    pass

    ws.resize(rows=max(len(table), 2), cols=len(header))
    ws.update(values=table, range_name="A1")   # RAW input: nothing is parsed as a formula
    ws.freeze(rows=1)
    ws.format("1:1", {"textFormat": {"bold": True}})
    status_col = header.index("Status")
    sh.batch_update({"requests": [{
        "setDataValidation": {
            "range": {"sheetId": ws.id, "startRowIndex": 1, "endRowIndex": len(table),
                      "startColumnIndex": status_col, "endColumnIndex": status_col + 1},
            "rule": {"condition": {"type": "ONE_OF_LIST",
                                   "values": [{"userEnteredValue": s} for s in STATUS_OPTIONS]},
                     "showCustomUi": True, "strict": False},
        }
    }]})
    return len(rows)
