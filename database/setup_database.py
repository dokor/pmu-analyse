"""Modèles et initialisation explicite de SQLite, sans écriture à l'import."""

from datetime import timedelta, timezone
from pathlib import Path

from sqlalchemy import (
    JSON,
    URL,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    create_engine,
    event,
    inspect,
    select,
)
from sqlalchemy.orm import Session, declarative_base
from sqlalchemy.types import TypeDecorator

Base = declarative_base()
DEFAULT_DB_PATH = Path("data/pmu_data.db")


class UTCDateTime(TypeDecorator):
    """SQLite stocke l'UTC sans suffixe ; Python manipule des instants avec fuseau."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Un instant doit comporter un fuseau horaire")
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        return value.replace(tzinfo=timezone.utc) if value is not None else None


class Reunion(Base):
    __tablename__ = "pmu_reunions"

    id = Column(Integer, primary_key=True)
    cached = Column(Integer)
    timezoneOffset = Column(Integer)
    dateReunion = Column(UTCDateTime)
    jourReunion = Column(Date)
    numOfficiel = Column(Integer)
    numOfficielReunionPrecedente = Column(Integer)
    numOfficielReunionSuivante = Column(Integer)
    numExterne = Column(Integer)
    nature = Column(String)
    audience = Column(String)
    statut = Column(String)
    disciplinesMere = Column(JSON)
    specialites = Column(JSON)
    derniereReunion = Column(String)
    reportPlusFpaMax = Column(Integer)
    hippodrome_code = Column(String, ForeignKey("pmu_hippodromes.code"))
    pays_code = Column(String, ForeignKey("pmu_pays.code"))
    nebulositeCode = Column(String)
    nebulositeLibelleCourt = Column(String)
    nebulositeLibelleLong = Column(String)
    temperature = Column(Integer)
    forceVent = Column(Integer)
    directionVent = Column(String)


class Hippodrome(Base):
    __tablename__ = "pmu_hippodromes"

    code = Column(String, primary_key=True)
    libelleCourt = Column(String)
    libelleLong = Column(String)


class Pays(Base):
    __tablename__ = "pmu_pays"

    code = Column(String, primary_key=True)
    libelle = Column(String)


class Course(Base):
    __tablename__ = "pmu_courses"

    id = Column(Integer, primary_key=True)
    # Nullable pour conserver les anciennes lignes non rattachables avec certitude.
    reunion_id = Column(Integer, ForeignKey("pmu_reunions.id"))
    numReunion = Column(Integer)
    numOrdre = Column(Integer)
    libelle = Column(String)
    heureDepart = Column(UTCDateTime)
    timezoneOffset = Column(Integer)
    distance = Column(Integer)
    distanceUnit = Column(String)
    corde = Column(String)
    nombreDeclaresPartants = Column(Integer)
    discipline = Column(String)
    specialite = Column(String)
    hippodrome_code = Column(String, ForeignKey("pmu_hippodromes.code"))
    ordreArrivee = Column(JSON)


class Participant(Base):
    __tablename__ = "pmu_participants"

    id = Column(Integer, primary_key=True)
    course_id = Column(Integer, ForeignKey("pmu_courses.id"), nullable=False)
    numPmu = Column(Integer, nullable=False)
    # Conserve les champs utiles à une future analyse.
    data = Column(JSON, nullable=False)


UNIQUE_INDEXES = (
    Index("uq_reunion_jour_numero", Reunion.jourReunion, Reunion.numOfficiel, unique=True),
    Index("uq_course_reunion_numero", Course.reunion_id, Course.numOrdre, unique=True),
    Index("uq_participant_course_numero", Participant.course_id, Participant.numPmu, unique=True),
)


def create_database_engine(db_path=DEFAULT_DB_PATH):
    path = Path(db_path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(URL.create("sqlite", database=str(path)))

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        # Contrôle explicite des transactions, y compris les migrations DDL, sur Python 3.11+.
        connection.isolation_level = None
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    @event.listens_for(engine, "begin")
    def begin_transaction(connection):
        connection.exec_driver_sql("BEGIN")

    return engine


def initialize_database(engine):
    """Met à niveau le prototype sans supprimer de données."""
    with engine.begin() as connection:
        schema = inspect(connection)
        additions = {
            "pmu_reunions": ("jourReunion", "DATE"),
            "pmu_courses": ("reunion_id", "INTEGER REFERENCES pmu_reunions(id)"),
        }
        legacy = False
        for table, (column, sql_type) in additions.items():
            if schema.has_table(table):
                columns = {item["name"] for item in schema.get_columns(table)}
                if column not in columns:
                    connection.exec_driver_sql(
                        f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}"
                    )
                    legacy = True
        Base.metadata.create_all(connection)
        if legacy:
            _backfill_legacy_data(connection)
        for index in UNIQUE_INDEXES:
            index.create(connection, checkfirst=True)


def _backfill_legacy_data(connection):
    with Session(bind=connection) as session:
        meetings = {}
        for reunion in session.scalars(select(Reunion)):
            if reunion.jourReunion is None and reunion.dateReunion is not None:
                reunion.jourReunion = (
                    reunion.dateReunion + timedelta(milliseconds=reunion.timezoneOffset or 0)
                ).date()
            meetings.setdefault((reunion.jourReunion, reunion.numOfficiel), []).append(reunion)
        for course in session.scalars(select(Course).where(Course.reunion_id.is_(None))):
            if course.heureDepart is None:
                continue
            day = (course.heureDepart + timedelta(milliseconds=course.timezoneOffset or 0)).date()
            candidates = meetings.get((day, course.numReunion), [])
            # Les réunions du prototype ont perdu leur hippodrome. Ne pas deviner :
            # une course après minuit peut appartenir à la réunion de la veille.
            if (
                len(candidates) == 1
                and candidates[0].hippodrome_code is not None
                and candidates[0].hippodrome_code == course.hippodrome_code
            ):
                course.reunion_id = candidates[0].id
        session.flush()
