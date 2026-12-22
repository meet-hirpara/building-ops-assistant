import pytest

from app import config
from app.data import Store
from app.storage import Storage
from app.tools import ToolContext


@pytest.fixture(scope="session")
def store():
    return Store(config.DATA_DIR)


@pytest.fixture
def storage(tmp_path):
    return Storage(tmp_path / "test.db")


@pytest.fixture
def ctx(store, storage):
    return ToolContext(store=store, storage=storage, session_id="test")
