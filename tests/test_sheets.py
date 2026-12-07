"""Runs push_to_sheet against a fake gspread spreadsheet (no network)."""
import gspread

from phoenix_leads import export
from phoenix_leads.export import COLUMNS, push_to_sheet
from phoenix_leads.merge import build_leads
from phoenix_leads.models import Place


class FakeWorksheet:
    id = 123

    def __init__(self, values):
        self.values = values
        self.calls = []

    def get_all_values(self):
        return [list(r) for r in self.values]

    def resize(self, rows=None, cols=None):
        self.calls.append(("resize", rows, cols))

    def update(self, values, range_name=None):
        self.calls.append(("update", range_name))
        self.values = values

    def freeze(self, rows=None, cols=None):
        self.calls.append(("freeze", rows))

    def format(self, ranges, fmt):
        self.calls.append(("format", ranges))


class FakeSpreadsheet:
    def __init__(self, ws):
        self.ws = ws
        self.batches = []

    def worksheet(self, title):
        if self.ws is None:
            raise gspread.WorksheetNotFound(title)
        return self.ws

    def add_worksheet(self, title, rows, cols):
        self.ws = FakeWorksheet([])
        return self.ws

    def batch_update(self, body):
        self.batches.append(body)


def _patch(monkeypatch, sheet):
    class FakeClient:
        def open_by_key(self, key):
            assert key == "SHEET"
            return sheet
    monkeypatch.setattr(gspread, "service_account", lambda filename: FakeClient())


def _leads(store):
    store.upsert_place(Place("google", "g1", "Lotus of Siam", 36.1, -115.1, phone="+1 702-735-3033",
                             rating=4.5, rating_count=5000), "restaurants")
    store.upsert_place(Place("google", "g2", "=HYPERLINK(evil)", 36.2, -115.2), "restaurants")
    store.commit()
    return build_leads(store.places())


def test_first_push_creates_tab_and_writes_everything(monkeypatch, store, tmp_path):
    sheet = FakeSpreadsheet(None)
    _patch(monkeypatch, sheet)
    n = push_to_sheet(_leads(store), "SHEET", tmp_path / "sa.json", log=lambda s: None)
    ws = sheet.ws
    assert n == 2
    assert ws.values[0] == COLUMNS
    assert ("update", "A1") in ws.calls and ("freeze", 1) in ws.calls
    rule = sheet.batches[0]["requests"][0]["setDataValidation"]
    assert rule["range"]["startColumnIndex"] == COLUMNS.index("Status")
    assert [v["userEnteredValue"] for v in rule["rule"]["condition"]["values"]] == export.STATUS_OPTIONS


def test_second_push_keeps_team_edits(monkeypatch, store, tmp_path):
    leads = _leads(store)
    sheet = FakeSpreadsheet(None)
    _patch(monkeypatch, sheet)
    push_to_sheet(leads, "SHEET", tmp_path / "sa.json", log=lambda s: None)
    # The team edits the sheet the way gspread returns it (everything as text).
    table = [[str(c) for c in row] for row in sheet.ws.values]
    status = COLUMNS.index("Status")
    notes = COLUMNS.index("Notes")
    lotus = next(r for r in table[1:] if r[0] == "Lotus of Siam")
    lotus[status], lotus[notes] = "Demo Booked", "Owner wants a quote"
    sheet.ws.values = table
    push_to_sheet(leads, "SHEET", tmp_path / "sa.json", log=lambda s: None)
    lotus = next(r for r in sheet.ws.values[1:] if r[0] == "Lotus of Siam")
    assert lotus[status] == "Demo Booked" and lotus[notes] == "Owner wants a quote"
    assert lotus[COLUMNS.index("Rating")] == 4.5          # numbers stay numbers
    assert lotus[COLUMNS.index("Reviews")] == 5000
    assert len(sheet.ws.values) == 3                       # no duplicate rows
