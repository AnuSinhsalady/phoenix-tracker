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
