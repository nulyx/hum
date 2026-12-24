import pytest

from hum.db import Database


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "hum.db")
    yield database
    database.close()
