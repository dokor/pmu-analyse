"""Écritures dans la transaction fournie par l'appelant."""

from copy import deepcopy

from sqlalchemy import select

from database.setup_database import Course, Hippodrome, Participant, Pays, Reunion


def _attributes(model, data):
    return {
        column.name: data[column.name]
        for column in model.__table__.columns
        if column.name != "id" and column.name in data
    }


def _update(obj, values):
    for key, value in values.items():
        setattr(obj, key, value)
    return obj


def _save_reference(session, model, data):
    code = data.get("code")
    if not isinstance(code, str) or not code.strip():
        raise ValueError(f"Code manquant pour {model.__name__}")
    obj = session.get(model, code)
    if obj is None:
        obj = model(code=code)
        session.add(obj)
    return _update(obj, _attributes(model, data))


def save_pays(session, pays_data):
    return _save_reference(session, Pays, pays_data)


def save_hippodrome(session, hippodrome_data):
    return _save_reference(session, Hippodrome, hippodrome_data)


def save_reunions(session, reunion_data):
    values = _attributes(Reunion, reunion_data)
    reunion = session.scalar(
        select(Reunion).filter_by(
            jourReunion=values["jourReunion"], numOfficiel=values["numOfficiel"]
        )
    )
    if reunion is None:
        reunion = Reunion()
        session.add(reunion)
    _update(reunion, values)
    session.flush()
    return reunion


def save_courses(session, reunion, courses_data):
    courses = []
    seen = set()
    for data in courses_data:
        number = data["numOrdre"]
        if number in seen:
            raise ValueError(f"Numéro de course dupliqué : {number}")
        seen.add(number)
        course = session.scalar(select(Course).filter_by(reunion_id=reunion.id, numOrdre=number))
        if course is None:
            # Rattrapage des anciennes courses nocturnes non rattachées par la migration.
            course = session.scalar(
                select(Course).filter_by(
                    reunion_id=None,
                    numReunion=reunion.numOfficiel,
                    numOrdre=number,
                    heureDepart=data["heureDepart"],
                    hippodrome_code=data["hippodrome_code"],
                )
            )
        if course is None:
            course = Course()
            session.add(course)
        values = _attributes(Course, data)
        values["reunion_id"] = reunion.id
        values["numReunion"] = reunion.numOfficiel
        _update(course, values)
        courses.append(course)
    session.flush()
    return courses


def save_participants(session, course, participants_data):
    seen = set()
    for data in participants_data:
        number = data.get("numPmu")
        if type(number) is not int or number < 1 or number in seen:
            raise ValueError(f"Numéro de participant invalide ou dupliqué : {number}")
        seen.add(number)
        participant = session.scalar(
            select(Participant).filter_by(course_id=course.id, numPmu=number)
        )
        if participant is None:
            participant = Participant(course_id=course.id, numPmu=number)
            session.add(participant)
        participant.data = deepcopy(data)
