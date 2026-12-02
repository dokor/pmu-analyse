import json
from datetime import date
from unittest.mock import Mock, call

import pytest
import requests
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from database.setup_database import Course, Participant, Reunion
from scrapping.scrapping import (
    CollectionError,
    call_api_between_dates,
    fetch_json,
    get_race_dates,
)


def response(status=200, payload=None, headers=None):
    result = requests.Response()
    result.status_code = status
    result._content = json.dumps(payload).encode("utf-8")
    result._content_consumed = True
    result.headers.update(headers or {})
    return result


@pytest.fixture
def http_session(monkeypatch):
    session = Mock()
    session.__enter__ = Mock(return_value=session)
    session.__exit__ = Mock(return_value=False)
    monkeypatch.setattr("scrapping.scrapping.requests.Session", lambda: session)
    return session


@pytest.fixture
def sleep(monkeypatch):
    sleeper = Mock()
    monkeypatch.setattr("scrapping.scrapping.time.sleep", sleeper)
    return sleeper


def test_date_range_includes_both_ends_and_leap_day():
    assert get_race_dates(date(2024, 2, 28), date(2024, 3, 1)) == [
        "28022024",
        "29022024",
        "01032024",
    ]
    with pytest.raises(ValueError):
        get_race_dates(date(2024, 2, 2), date(2024, 2, 1))


def test_retry_same_url_and_respect_retry_after(sleep):
    session = Mock()
    session.get.side_effect = [
        response(429, headers={"Retry-After": "3"}),
        response(503),
        response(200, {"ok": True}),
    ]
    assert fetch_json(session, "https://example.test/R1", timeout=4) == {"ok": True}
    assert session.get.call_args_list == [call("https://example.test/R1", timeout=4)] * 3
    assert sleep.call_args_list == [call(3), call(2)]


@pytest.mark.parametrize(
    "error", [requests.Timeout("timeout"), requests.ConnectionError("offline")]
)
def test_network_errors_have_bounded_retries(error, sleep):
    session = Mock()
    session.get.side_effect = error
    with pytest.raises(CollectionError, match="3 tentatives"):
        fetch_json(session, "https://example.test/R1", retries=2)
    assert session.get.call_count == 3
    assert sleep.call_count == 2


def test_transient_error_can_recover(sleep):
    session = Mock()
    session.get.side_effect = [requests.Timeout(), response(200, {"ok": True})]
    assert fetch_json(session, "https://example.test/R1") == {"ok": True}


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_permanent_error_is_not_retried(status, sleep):
    session = Mock()
    session.get.return_value = response(status)
    with pytest.raises(CollectionError, match=f"HTTP {status}"):
        fetch_json(session, "https://example.test/R1")
    assert session.get.call_count == 1
    sleep.assert_not_called()


def test_invalid_json_stops_collection(sleep):
    session = Mock()
    result = response()
    result._content = b"not json"
    session.get.return_value = result
    with pytest.raises(CollectionError, match="JSON invalide"):
        fetch_json(session, "https://example.test/R1")
    assert session.get.call_count == 1


def test_collection_saves_fixture_and_stops_at_204(db_engine, reunion_data, http_session):
    http_session.get.side_effect = [response(200, reunion_data), response(204)]
    stats = call_api_between_dates(date(2024, 1, 1), date(2024, 1, 1), db_engine=db_engine)
    assert (stats.dates, stats.reunions, stats.courses) == (1, 1, 7)
    assert http_session.get.call_count == 2
    assert "/R2?" in http_session.get.call_args_list[1].args[0]
    with Session(db_engine) as session:
        assert session.scalar(select(func.count()).select_from(Course)) == 7


def test_collection_advances_to_next_day(db_engine, http_session):
    http_session.get.side_effect = [response(204), response(204)]
    stats = call_api_between_dates(date(2024, 1, 1), date(2024, 1, 2), db_engine=db_engine)
    assert stats.dates == 2
    assert "/02012024/R1?" in http_session.get.call_args_list[1].args[0]


def test_persistent_http_error_does_not_skip_to_next_reunion(db_engine, http_session, sleep):
    http_session.get.side_effect = lambda *a, **k: response(500)
    with pytest.raises(CollectionError, match="3 tentatives"):
        call_api_between_dates(date(2024, 1, 1), date(2024, 1, 1), db_engine=db_engine)
    assert http_session.get.call_count == 3
    assert all("/R1?" in item.args[0] for item in http_session.get.call_args_list)


def test_reunion_limit_stops_unbounded_success_responses(db_engine, reunion_data, http_session):
    http_session.get.return_value = response(200, reunion_data)
    with pytest.raises(CollectionError, match="Limite de 1"):
        call_api_between_dates(
            date(2024, 1, 1), date(2024, 1, 1), db_engine=db_engine, max_reunions=1
        )
    assert http_session.get.call_count == 1


def test_mismatched_response_is_not_saved(db_engine, reunion_data, http_session):
    reunion_data["numOfficiel"] = 2
    for course in reunion_data["courses"]:
        course["numReunion"] = 2
    http_session.get.return_value = response(200, reunion_data)
    with pytest.raises(CollectionError, match="ne correspond pas"):
        call_api_between_dates(date(2024, 1, 1), date(2024, 1, 1), db_engine=db_engine)
    with Session(db_engine) as session:
        assert session.scalar(select(func.count()).select_from(Reunion)) == 0


def test_collect_participants(db_engine, reunion_data, participants_data, http_session):
    reunion_data["courses"] = reunion_data["courses"][:1]
    http_session.get.side_effect = [
        response(200, reunion_data),
        response(200, {"participants": participants_data}),
        response(204),
    ]
    stats = call_api_between_dates(
        date(2024, 1, 1), date(2024, 1, 1), db_engine=db_engine, include_participants=True
    )
    assert stats.participants == len(participants_data)
    assert "/R1/C1/participants?" in http_session.get.call_args_list[1].args[0]
    with Session(db_engine) as session:
        assert session.scalar(select(func.count()).select_from(Participant)) == len(
            participants_data
        )


def test_failed_participant_request_does_not_save_partial_meeting(
    db_engine, reunion_data, http_session
):
    http_session.get.side_effect = [response(200, reunion_data), response(403)]
    with pytest.raises(CollectionError, match="HTTP 403"):
        call_api_between_dates(
            date(2024, 1, 1), date(2024, 1, 1), db_engine=db_engine, include_participants=True
        )
    with Session(db_engine) as session:
        assert session.scalar(select(func.count()).select_from(Reunion)) == 0
