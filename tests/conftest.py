import json
from pathlib import Path

import pytest

from database.setup_database import create_database_engine, initialize_database

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def reunion_data():
    return json.loads(
        (ROOT / "example_response/response_programme_01012024_R1.json").read_text(encoding="utf-8")
    )


@pytest.fixture
def participants_data():
    return json.loads(
        (ROOT / "example_response/response_programme_01012024_R1_C1_participants.json").read_text(
            encoding="utf-8"
        )
    )["participants"]


@pytest.fixture
def db_engine(tmp_path):
    engine = create_database_engine(tmp_path / "pmu.db")
    initialize_database(engine)
    yield engine
    engine.dispose()
