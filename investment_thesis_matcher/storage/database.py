"""SQLite persistence for investor profiles, startups and match records.

Deliberately dependency-free (stdlib ``sqlite3``): TEN Capital can point
``ITM_DATABASE_PATH`` at a shared file, or swap this module for a Postgres
implementation behind the same four public methods without touching the engine.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from ..config import CONFIG, AppConfig
from ..models.investor import InvestorProfile
from ..models.match_result import MatchResult
from ..models.startup import StartupProfile
from ..reports.json_export import build_record

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS investors (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    name              TEXT NOT NULL,
    firm              TEXT,
    email             TEXT,
    investor_type     TEXT,
    consent_status    TEXT NOT NULL DEFAULT 'Unknown',
    consent_timestamp TEXT,
    profile_json      TEXT NOT NULL,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,
    UNIQUE (name, firm)
);

CREATE TABLE IF NOT EXISTS startups (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL,
    sector       TEXT,
    stage        TEXT,
    geography    TEXT,
    source_file  TEXT,
    profile_json TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    UNIQUE (name, source_file)
);

CREATE TABLE IF NOT EXISTS matches (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    investor_id       INTEGER REFERENCES investors(id) ON DELETE SET NULL,
    startup_id        INTEGER REFERENCES startups(id) ON DELETE SET NULL,
    investor_name     TEXT NOT NULL,
    investor_firm     TEXT,
    startup_name      TEXT NOT NULL,
    overall_score     REAL NOT NULL,
    constraint_status TEXT NOT NULL,
    confidence        REAL NOT NULL,
    recommendation    TEXT NOT NULL,
    consent_status    TEXT NOT NULL,
    record_json       TEXT NOT NULL,
    analyzed_at       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_matches_startup ON matches (startup_name);
CREATE INDEX IF NOT EXISTS idx_matches_investor ON matches (investor_name);
CREATE INDEX IF NOT EXISTS idx_matches_score ON matches (overall_score DESC);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class MatchDatabase:
    """Thin, explicit persistence layer. No ORM, no magic."""

    def __init__(self, path: str | Path | None = None, config: AppConfig = CONFIG) -> None:
        self.path = Path(path) if path else Path(config.database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialise()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(str(self.path))
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialise(self) -> None:
        with self.connect() as connection:
            connection.executescript(SCHEMA)
        logger.debug("Database ready at %s", self.path)

    # -- writes -------------------------------------------------------- #

    def save_investor(self, investor: InvestorProfile) -> int:
        payload = json.dumps(investor.to_dict(), default=str)
        now = _now()
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO investors
                    (name, firm, email, investor_type, consent_status,
                     consent_timestamp, profile_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name, firm) DO UPDATE SET
                    email = excluded.email,
                    investor_type = excluded.investor_type,
                    consent_status = excluded.consent_status,
                    consent_timestamp = excluded.consent_timestamp,
                    profile_json = excluded.profile_json,
                    updated_at = excluded.updated_at
                """,
                (
                    investor.identity.name,
                    investor.identity.firm,
                    investor.identity.email,
                    investor.identity.investor_type.value,
                    investor.consent.consent_status.value,
                    investor.consent.consent_timestamp.isoformat()
                    if investor.consent.consent_timestamp
                    else None,
                    payload,
                    now,
                    now,
                ),
            )
            if cursor.lastrowid:
                return int(cursor.lastrowid)
            row = connection.execute(
                "SELECT id FROM investors WHERE name = ? AND firm = ?",
                (investor.identity.name, investor.identity.firm),
            ).fetchone()
            return int(row["id"]) if row else -1

    def save_startup(self, startup: StartupProfile) -> int:
        payload = json.dumps(startup.to_dict(), default=str)
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO startups
                    (name, sector, stage, geography, source_file, profile_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name, source_file) DO UPDATE SET
                    sector = excluded.sector,
                    stage = excluded.stage,
                    geography = excluded.geography,
                    profile_json = excluded.profile_json
                """,
                (
                    startup.company_name,
                    startup.get("sector"),
                    startup.get("stage"),
                    startup.get("headquarters"),
                    startup.source_file or "",
                    payload,
                    _now(),
                ),
            )
            if cursor.lastrowid:
                return int(cursor.lastrowid)
            row = connection.execute(
                "SELECT id FROM startups WHERE name = ? AND source_file = ?",
                (startup.company_name, startup.source_file or ""),
            ).fetchone()
            return int(row["id"]) if row else -1

    def save_match(
        self,
        result: MatchResult,
        investor: Optional[InvestorProfile] = None,
        startup: Optional[StartupProfile] = None,
    ) -> int:
        investor_id = self.save_investor(investor) if investor else None
        startup_id = self.save_startup(startup) if startup else None
        record = json.dumps(build_record(result, investor, startup), default=str)
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO matches
                    (investor_id, startup_id, investor_name, investor_firm, startup_name,
                     overall_score, constraint_status, confidence, recommendation,
                     consent_status, record_json, analyzed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    investor_id,
                    startup_id,
                    result.investor_name,
                    result.investor_firm,
                    result.startup_name,
                    result.overall_score,
                    result.constraint_status.value,
                    result.confidence,
                    result.recommendation.value,
                    result.consent_status,
                    record,
                    result.analyzed_at.isoformat(),
                ),
            )
            return int(cursor.lastrowid or -1)

    # -- reads --------------------------------------------------------- #

    def list_investors(self) -> List[Dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT id, name, firm, email, investor_type, consent_status, updated_at "
                "FROM investors ORDER BY updated_at DESC"
            ).fetchall()
        return [dict(row) for row in rows]

    def load_investor(self, investor_id: int) -> Optional[InvestorProfile]:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT profile_json FROM investors WHERE id = ?", (investor_id,)
            ).fetchone()
        if not row:
            return None
        return InvestorProfile.from_dict(json.loads(row["profile_json"]))

    def list_matches(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT id, investor_name, investor_firm, startup_name, overall_score, "
                "constraint_status, confidence, recommendation, analyzed_at "
                "FROM matches ORDER BY analyzed_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def matches_for_startup(self, startup_name: str) -> List[Dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM matches WHERE startup_name = ? ORDER BY overall_score DESC",
                (startup_name,),
            ).fetchall()
        return [dict(row) for row in rows]

    def load_record(self, match_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT record_json FROM matches WHERE id = ?", (match_id,)
            ).fetchone()
        return json.loads(row["record_json"]) if row else None


__all__ = ["MatchDatabase", "SCHEMA"]
