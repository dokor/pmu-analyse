"""Ligne de commande de pmu-analyse."""

import argparse
import logging
import math
from datetime import date
from logging.handlers import RotatingFileHandler
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

from database.setup_database import DEFAULT_DB_PATH, create_database_engine
from scrapping.scrapping import CollectionError, call_api_between_dates


def _date(value):
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Date attendue au format AAAA-MM-JJ") from exc


def _positive_float(value):
    try:
        number = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Nombre positif attendu") from exc
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("Nombre positif attendu")
    return number


def _nonnegative_int(value):
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Entier positif ou nul attendu") from exc
    if number < 0:
        raise argparse.ArgumentTypeError("Entier positif ou nul attendu")
    return number


def build_parser():
    parser = argparse.ArgumentParser(description="Collecte des courses PMU dans SQLite")
    parser.add_argument("--start-date", type=_date, required=True, help="Premier jour, AAAA-MM-JJ")
    parser.add_argument(
        "--end-date", type=_date, required=True, help="Dernier jour inclus, AAAA-MM-JJ"
    )
    parser.add_argument(
        "--db-path", type=Path, default=DEFAULT_DB_PATH, help="Fichier SQLite de sortie"
    )
    parser.add_argument(
        "--timeout", type=_positive_float, default=20, help="Délai HTTP en secondes"
    )
    parser.add_argument(
        "--retries",
        type=_nonnegative_int,
        default=2,
        help="Tentatives supplémentaires sur timeout, erreur réseau, 429 ou 5xx transitoire",
    )
    parser.add_argument(
        "--max-reunions",
        type=_nonnegative_int,
        default=100,
        help="Limite de sécurité par jour (défaut : 100)",
    )
    parser.add_argument(
        "--participants", action="store_true", help="Collecter aussi les participants"
    )
    parser.add_argument("--log-file", type=Path, help="Fichier de logs avec rotation")
    parser.add_argument("--verbose", action="store_true", help="Activer les logs de diagnostic")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.start_date > args.end_date:
        parser.error("--start-date doit précéder ou égaler --end-date")
    if args.max_reunions < 1:
        parser.error("--max-reunions doit être supérieur à zéro")

    handlers = [logging.StreamHandler()]
    engine = None
    try:
        if args.log_file:
            args.log_file.parent.mkdir(parents=True, exist_ok=True)
            handlers.append(
                RotatingFileHandler(
                    args.log_file, maxBytes=5_000_000, backupCount=2, encoding="utf-8"
                )
            )
        logging.basicConfig(
            level=logging.DEBUG if args.verbose else logging.INFO,
            format="%(asctime)s - %(levelname)s - %(message)s",
            handlers=handlers,
            force=True,
        )
        engine = create_database_engine(args.db_path)
        stats = call_api_between_dates(
            args.start_date,
            args.end_date,
            db_engine=engine,
            timeout=args.timeout,
            retries=args.retries,
            max_reunions=args.max_reunions,
            include_participants=args.participants,
        )
        logging.info(
            "Collecte terminée : %s jour(s), %s réunion(s), %s course(s), %s participant(s). Base : %s",
            stats.dates,
            stats.reunions,
            stats.courses,
            stats.participants,
            args.db_path.resolve(),
        )
        return 0
    except (CollectionError, SQLAlchemyError, ValueError, OSError) as exc:
        logging.error("Collecte interrompue : %s", exc)
        return 1
    finally:
        if engine is not None:
            engine.dispose()
        for handler in handlers:
            handler.close()
            logging.getLogger().removeHandler(handler)


if __name__ == "__main__":
    raise SystemExit(main())
