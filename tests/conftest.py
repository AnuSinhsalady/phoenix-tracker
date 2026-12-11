import pytest

from phoenix_leads.db import Budget, Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "test.db")
    yield s
    s.close()


@pytest.fixture
def budget(store):
    return Budget(store)


# The crm/ scripts are plain modules, not a package: make them importable for their tests.
import sys
from pathlib import Path

_CRM = str(Path(__file__).resolve().parent.parent / "crm")
if _CRM not in sys.path:
    sys.path.insert(0, _CRM)
