import shutil
import sqlite3
from copy import deepcopy
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from data_traitement.traitement import normalize_reunion, save_race_data, utc_from_milliseconds
from database.setup_database import (
    Course,
    Hippodrome,
    Participant,
    Pays,
    Reunion,
    create_database_engine,
    initialize_database,
)
from tests.conftest import ROOT


def count(session, model):
    return session.scalar(select(func.count()).select_from(model))


def test_import_preserves_links_local_day_and_input(db_engine, reunion_data):
    original = deepcopy(reunion_data)
    assert save_race_data(reunion_data, db_engine) == 7
    save_race_data(reunion_data, db_engine)
    assert reunion_data == original
    with Session(db_engine) as session:
        reunion = session.scalar(select(Reunion))
        assert reunion.hippodrome_code == "VIN"
        assert reunion.pays_code == "FRA"
        assert reunion.jourReunion == date(2024, 1, 1)
        assert reunion.dateReunion == datetime(2023, 12, 31, 23, tzinfo=timezone.utc)
        assert count(session, Reunion) == 1
        assert count(session, Course) == 7
        assert count(session, Pays) == count(session, Hippodrome) == 1
        assert all(course.reunion_id == reunion.id for course in session.scalars(select(Course)))
        assert session.connection().exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []


def test_reimport_updates_results_and_start_time_without_duplicates(db_engine, reunion_data):
    reunion_data["courses"][0].pop("ordreArrivee", None)
    save_race_data(reunion_data, db_engine)
    with Session(db_engine) as session:
        original_id = session.scalar(select(Course).filter_by(numOrdre=1)).id
    reunion_data["courses"][0]["ordreArrivee"] = [[3], [1], [2]]
    reunion_data["courses"][0]["heureDepart"] += 300_000
    reunion_data["hippodrome"]["libelleCourt"] = "Vincennes actualisé"
    save_race_data(reunion_data, db_engine)
    with Session(db_engine) as session:
        course = session.scalar(select(Course).filter_by(numOrdre=1))
        assert course.id == original_id
        assert course.ordreArrivee == [[3], [1], [2]]
        assert course.heureDepart == utc_from_milliseconds(
            reunion_data["courses"][0]["heureDepart"]
        )
        assert count(session, Course) == 7
        assert session.get(Hippodrome, "VIN").libelleCourt == "Vincennes actualisé"


def test_same_numbers_on_different_days_are_distinct(db_engine, reunion_data):
    save_race_data(reunion_data, db_engine)
    reunion_data["dateReunion"] += 86_400_000
    for course in reunion_data["courses"]:
        course["heureDepart"] += 86_400_000
    save_race_data(reunion_data, db_engine)
    with Session(db_engine) as session:
        assert count(session, Reunion) == 2
        assert count(session, Course) == 14


def test_failed_meeting_rolls_back_references_and_courses(db_engine, reunion_data):
    reunion_data["courses"].append(deepcopy(reunion_data["courses"][0]))
    with pytest.raises(ValueError, match="dupliqué"):
        save_race_data(reunion_data, db_engine)
    with Session(db_engine) as session:
        for model in (Pays, Hippodrome, Reunion, Course):
            assert count(session, model) == 0
    # La connexion reste utilisable après l'échec.
    reunion_data["courses"].pop()
    save_race_data(reunion_data, db_engine)


def test_participants_are_saved_and_refreshed(db_engine, reunion_data, participants_data):
    original = deepcopy(participants_data)
    save_race_data(reunion_data, db_engine, {1: participants_data})
    assert participants_data == original
    participants_data[0]["statut"] = "NON_PARTANT"
    save_race_data(reunion_data, db_engine, {1: participants_data})
    with Session(db_engine) as session:
        assert count(session, Participant) == len(participants_data)
        participant = session.scalar(select(Participant).filter_by(numPmu=1))
        assert participant.data["statut"] == "NON_PARTANT"
        assert participant.data["nom"] == original[0]["nom"]
        assert session.get(Course, participant.course_id).numOrdre == 1


def test_failed_refresh_rolls_back_existing_data(db_engine, reunion_data, participants_data):
    save_race_data(reunion_data, db_engine)
    old_label = reunion_data["hippodrome"]["libelleCourt"]
    reunion_data["hippodrome"]["libelleCourt"] = "Ne doit pas être enregistré"
    bad_participants = [participants_data[0], participants_data[0]]
    with pytest.raises(ValueError, match="dupliqué"):
        save_race_data(reunion_data, db_engine, {1: bad_participants})
    with Session(db_engine) as session:
        assert session.get(Hippodrome, "VIN").libelleCourt == old_label
        assert count(session, Participant) == 0
        assert count(session, Course) == 7


@pytest.mark.parametrize("offset", [0, 3_600_000, 7_200_000, -18_000_000])
def test_meeting_day_uses_pmu_offset(reunion_data, offset):
    reunion_data["dateReunion"] = int(datetime(2024, 7, 1, tzinfo=timezone.utc).timestamp() * 1000)
    reunion_data["dateReunion"] -= offset
    reunion_data["timezoneOffset"] = offset
    normalized, _ = normalize_reunion(reunion_data)
    assert normalized["jourReunion"] == date(2024, 7, 1)


@pytest.mark.parametrize("value", [None, "1704063600000", True, float("nan"), float("inf")])
def test_invalid_timestamps_are_rejected(value):
    with pytest.raises(ValueError, match="Horodatage"):
        utc_from_milliseconds(value)


def test_foreign_keys_are_enforced(db_engine):
    with pytest.raises(IntegrityError), Session(db_engine) as session, session.begin():
        session.add(Participant(course_id=999, numPmu=1, data={}))


def test_legacy_database_migration_and_reimport(tmp_path, reunion_data):
    path = tmp_path / "legacy.db"
    shutil.copyfile(ROOT / "database/db/pmu_data.db", path)
    engine = create_database_engine(path)
    try:
        initialize_database(engine)
        initialize_database(engine)
        with Session(engine) as session:
            assert count(session, Reunion) == 59
            assert count(session, Course) == 368
            # Ces liens ne sont pas déduits d'une date de départ potentiellement après minuit.
            assert (
                session.scalar(
                    select(func.count()).select_from(Course).where(Course.reunion_id.is_not(None))
                )
                == 0
            )
            reunion = session.scalar(
                select(Reunion).filter_by(jourReunion=date(2024, 1, 1), numOfficiel=1)
            )
            reunion_id = reunion.id
            assert reunion.hippodrome_code is None  # Ancien défaut, réparé par le réimport.
        save_race_data(reunion_data, engine)
        with Session(engine) as session:
            assert count(session, Reunion) == 59
            assert count(session, Course) == 368
            assert session.get(Reunion, reunion_id).hippodrome_code == "VIN"
            assert session.get(Reunion, reunion_id).pays_code == "FRA"
            assert session.connection().exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []
    finally:
        engine.dispose()


def test_failed_legacy_migration_leaves_original_schema_and_rows(tmp_path):
    path = tmp_path / "duplicate.db"
    shutil.copyfile(ROOT / "database/db/pmu_data.db", path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            'INSERT INTO pmu_reunions ("dateReunion", "timezoneOffset", "numOfficiel") '
            'SELECT "dateReunion", "timezoneOffset", "numOfficiel" FROM pmu_reunions LIMIT 1'
        )
    engine = create_database_engine(path)
    try:
        with pytest.raises(IntegrityError):
            initialize_database(engine)
        with sqlite3.connect(path) as connection:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(pmu_reunions)")}
            assert "jourReunion" not in columns
            assert connection.execute("SELECT COUNT(*) FROM pmu_reunions").fetchone()[0] == 60
            assert connection.execute("SELECT COUNT(*) FROM pmu_courses").fetchone()[0] == 368
    finally:
        engine.dispose()
