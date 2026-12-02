"""Collecte HTTP bornée et sauvegarde atomique des réunions."""

import logging
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import requests

from data_traitement.traitement import normalize_reunion, save_race_data
from database.setup_database import create_database_engine, initialize_database

LOGGER = logging.getLogger(__name__)
API_BASE_URL = "https://online.turfinfo.api.pmu.fr/rest/client/61/programme"
RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


class CollectionError(RuntimeError):
    """La collecte ne peut pas continuer sans ignorer une erreur."""


@dataclass
class CollectionStats:
    dates: int = 0
    reunions: int = 0
    courses: int = 0
    participants: int = 0


def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if not isinstance(value, date):
        raise ValueError("Une date de début et une date de fin sont requises")
    return value


def get_race_dates(start_date, end_date):
    current_date, last_date = _as_date(start_date), _as_date(end_date)
    if current_date > last_date:
        raise ValueError("La date de début doit précéder ou égaler la date de fin")
    race_dates = []
    while current_date <= last_date:
        race_dates.append(current_date.strftime("%d%m%Y"))
        current_date += timedelta(days=1)
    return race_dates


def _retry_delay(response, attempt):
    delay = 2**attempt
    if response is not None:
        value = response.headers.get("Retry-After")
        if value:
            try:
                delay = float(value)
            except ValueError:
                try:
                    retry_at = parsedate_to_datetime(value)
                    delay = (retry_at - datetime.now(timezone.utc)).total_seconds()
                except (TypeError, ValueError, OverflowError):
                    pass
    return min(60, max(0, delay))


def fetch_json(session, url, *, timeout=20, retries=2):
    """Réessaie la même URL, au plus retries + 1 fois ; 204 signifie absence de données."""
    for attempt in range(retries + 1):
        response = None
        try:
            response = session.get(url, timeout=timeout)
            if response.status_code == 204:
                return None
            if response.status_code == 200:
                try:
                    data = response.json()
                except ValueError as exc:
                    raise CollectionError(f"JSON invalide : {url}") from exc
                if not isinstance(data, dict):
                    raise CollectionError(f"Objet JSON attendu : {url}")
                return data
            if response.status_code not in RETRYABLE_STATUSES:
                raise CollectionError(f"Erreur HTTP {response.status_code} : {url}")
            reason = f"HTTP {response.status_code}"
        except requests.RequestException as exc:
            reason = str(exc)
        finally:
            if response is not None:
                response.close()
        if attempt == retries:
            raise CollectionError(f"Échec après {retries + 1} tentatives : {url} ({reason})")
        delay = _retry_delay(response, attempt)
        LOGGER.warning("Nouvelle tentative pour %s dans %.1f s (%s)", url, delay, reason)
        time.sleep(delay)


def scrap_participants(
    date_string, reunion_number, data, session, *, api_base_url=API_BASE_URL, timeout=20, retries=2
):
    participants = {}
    for course in data.get("courses", []):
        number = course["numOrdre"]
        url = (
            f"{api_base_url.rstrip('/')}/{date_string}/R{reunion_number}/C{number}"
            "/participants?specialisation=INTERNET"
        )
        payload = fetch_json(session, url, timeout=timeout, retries=retries)
        rows = [] if payload is None else payload.get("participants")
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise CollectionError(f"Liste de participants invalide : {url}")
        participants[number] = rows
    return participants


def call_api_between_dates(
    start_date,
    end_date,
    *,
    db_engine=None,
    timeout=20,
    retries=2,
    max_reunions=100,
    include_participants=False,
    api_base_url=API_BASE_URL,
):
    dates = get_race_dates(start_date, end_date)
    if timeout <= 0 or retries < 0 or max_reunions < 1:
        raise ValueError(
            "Timeout et limite positifs, nombre de tentatives supplémentaires positif ou nul"
        )
    owns_engine = db_engine is None
    if owns_engine:
        db_engine = create_database_engine()
    stats = CollectionStats()
    try:
        initialize_database(db_engine)
        with requests.Session() as session:
            session.headers.update(
                {
                    "Accept": "application/json",
                    "User-Agent": "pmu-analyse/0.1",
                }
            )
            for date_string in dates:
                for number in range(1, max_reunions + 1):
                    url = (
                        f"{api_base_url.rstrip('/')}/{date_string}/R{number}"
                        "?specialisation=INTERNET"
                    )
                    data = fetch_json(session, url, timeout=timeout, retries=retries)
                    if data is None:
                        LOGGER.info("Fin des réunions le %s à R%s", date_string, number)
                        break
                    normalized, _ = normalize_reunion(data)
                    requested_day = datetime.strptime(date_string, "%d%m%Y").date()
                    if (
                        normalized["numOfficiel"] != number
                        or normalized["jourReunion"] != requested_day
                    ):
                        raise CollectionError(f"La réunion reçue ne correspond pas à {url}")
                    participants = None
                    if include_participants:
                        participants = scrap_participants(
                            date_string,
                            number,
                            data,
                            session,
                            api_base_url=api_base_url,
                            timeout=timeout,
                            retries=retries,
                        )
                    stats.courses += save_race_data(data, db_engine, participants)
                    stats.reunions += 1
                    if participants is not None:
                        stats.participants += sum(len(rows) for rows in participants.values())
                    LOGGER.info("Réunion %s R%s enregistrée", date_string, number)
                else:
                    raise CollectionError(
                        f"Limite de {max_reunions} réunions atteinte le {date_string}, collecte arrêtée"
                    )
                stats.dates += 1
    finally:
        if owns_engine:
            db_engine.dispose()
    return stats
