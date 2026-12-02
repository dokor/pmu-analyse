"""Normalise une copie du JSON et enregistre une réunion de façon atomique."""

from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from database.database import (
    save_courses,
    save_hippodrome,
    save_participants,
    save_pays,
    save_reunions,
)


def utc_from_milliseconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Horodatage PMU invalide")
    try:
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
    except (ValueError, OverflowError, OSError) as exc:
        raise ValueError("Horodatage PMU invalide") from exc


def normalize_reunion(reunion_data):
    if not isinstance(reunion_data, dict):
        raise ValueError("Une réunion doit être un objet JSON")
    data = dict(reunion_data)
    number = data.get("numOfficiel")
    if type(number) is not int or number < 1:
        raise ValueError("Numéro de réunion invalide")
    data["dateReunion"] = utc_from_milliseconds(data.get("dateReunion"))
    offset = data.get("timezoneOffset", 0)
    if type(offset) is not int or abs(offset) > 24 * 60 * 60 * 1000:
        raise ValueError("Décalage horaire PMU invalide")
    data["jourReunion"] = (data["dateReunion"] + timedelta(milliseconds=offset)).date()
    for field in ("pays", "hippodrome"):
        if not isinstance(data.get(field), dict) or not data[field].get("code"):
            raise ValueError(f"{field} manquant dans la réunion")
    data["hippodrome_code"] = data["hippodrome"]["code"]
    data["pays_code"] = data["pays"]["code"]
    raw_courses = data.get("courses", [])
    if not isinstance(raw_courses, list):
        raise ValueError("Les courses doivent être une liste")
    courses = []
    for raw in raw_courses:
        if not isinstance(raw, dict):
            raise ValueError("Une course doit être un objet JSON")
        course = dict(raw)
        if type(course.get("numOrdre")) is not int or course["numOrdre"] < 1:
            raise ValueError("Numéro de course invalide")
        if course.get("numReunion", number) != number:
            raise ValueError("La course ne correspond pas à la réunion")
        course["heureDepart"] = utc_from_milliseconds(course.get("heureDepart"))
        course["hippodrome_code"] = data["hippodrome_code"]
        courses.append(course)
    return data, courses


def save_race_data(reunion_data, db_engine, participants_by_course=None):
    data, normalized_courses = normalize_reunion(reunion_data)
    with Session(db_engine) as session, session.begin():
        save_pays(session, data["pays"])
        save_hippodrome(session, data["hippodrome"])
        session.flush()
        reunion = save_reunions(session, data)
        courses = save_courses(session, reunion, normalized_courses)
        if participants_by_course is not None:
            for course in courses:
                save_participants(session, course, participants_by_course.get(course.numOrdre, []))
    return len(normalized_courses)
