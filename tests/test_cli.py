import json
import subprocess
import sys
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import main
from database.setup_database import Course, Participant, Reunion, create_database_engine
from scrapping.scrapping import CollectionError, call_api_between_dates


def test_help_and_import_have_no_database_side_effects(tmp_path):
    result = subprocess.run(
        [sys.executable, "-c", "import main"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    result = subprocess.run(
        [sys.executable, "-m", "main", "--help"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert "--start-date" in result.stdout
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--start-date", "invalid", "--end-date", "2024-01-01"],
        ["--start-date", "2024-02-01", "--end-date", "2024-01-01"],
        ["--start-date", "2024-01-01", "--end-date", "2024-01-01", "--timeout", "0"],
        ["--start-date", "2024-01-01", "--end-date", "2024-01-01", "--timeout", "nan"],
        ["--start-date", "2024-01-01", "--end-date", "2024-01-01", "--retries", "-1"],
        ["--start-date", "2024-01-01", "--end-date", "2024-01-01", "--max-reunions", "0"],
    ],
)
def test_invalid_arguments_fail_before_creating_database(tmp_path, monkeypatch, args):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as exc:
        main.main(args)
    assert exc.value.code == 2
    assert list(tmp_path.iterdir()) == []


def test_cli_returns_failure_and_explains_collection_error(tmp_path, monkeypatch, capsys):
    def fail(*args, **kwargs):
        raise CollectionError("Erreur HTTP 403")

    monkeypatch.setattr(main, "call_api_between_dates", fail)
    exit_code = main.main(
        [
            "--start-date",
            "2024-01-01",
            "--end-date",
            "2024-01-01",
            "--db-path",
            str(tmp_path / "output.db"),
        ]
    )
    assert exit_code == 1
    assert "Erreur HTTP 403" in capsys.readouterr().err


def test_cli_end_to_end_over_http(tmp_path, monkeypatch, capsys, reunion_data, participants_data):
    """Exerce argparse, requests, le JSON, la transaction et la vraie base SQLite."""
    payload = dict(reunion_data)
    payload["courses"] = payload["courses"][:1]
    requests_seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests_seen.append(self.path)
            if "/R1/C1/participants?" in self.path:
                body = json.dumps({"participants": participants_data}).encode("utf-8")
                self.send_response(200)
            elif "/R1?" in self.path:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(200)
            else:
                body = b""
                self.send_response(204)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    endpoint = f"http://127.0.0.1:{server.server_port}/programme"

    def collect(*args, **kwargs):
        return call_api_between_dates(*args, **kwargs, api_base_url=endpoint)

    monkeypatch.setattr(main, "call_api_between_dates", collect)
    db_path = tmp_path / "nested" / "output.db"
    args = [
        "--start-date",
        "2024-01-01",
        "--end-date",
        "2024-01-01",
        "--db-path",
        str(db_path),
        "--participants",
        "--timeout",
        "2",
        "--retries",
        "0",
        "--log-file",
        str(tmp_path / "logs/run.log"),
    ]
    try:
        assert main.main(args) == 0
        payload["courses"][0]["ordreArrivee"] = [[2], [1]]
        payload["courses"][0]["heureDepart"] += 60_000
        assert main.main(args) == 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    assert len(requests_seen) == 6
    assert "Collecte terminée" in capsys.readouterr().err
    assert "Collecte terminée" in (tmp_path / "logs/run.log").read_text(encoding="utf-8")
    engine = create_database_engine(db_path)
    try:
        with Session(engine) as session:
            assert session.scalar(select(func.count()).select_from(Reunion)) == 1
            assert session.scalar(select(func.count()).select_from(Course)) == 1
            assert session.scalar(select(Course)).ordreArrivee == [[2], [1]]
            assert session.scalar(select(Reunion)).jourReunion == date(2024, 1, 1)
            assert session.scalar(select(func.count()).select_from(Participant)) == len(
                participants_data
            )
    finally:
        engine.dispose()
