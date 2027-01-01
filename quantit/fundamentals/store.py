"""SQLite archive for fundamentals snapshots. Independent of paper accounts."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import threading

_LOCK = threading.Lock()
SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS snapshots (
  ticker TEXT PRIMARY KEY,
  company TEXT NOT NULL DEFAULT '',
  market TEXT NOT NULL DEFAULT 'US',
  form TEXT NOT NULL DEFAULT '',
  period TEXT,
  filing_date TEXT,
  accession TEXT NOT NULL DEFAULT '',
  edgar_url TEXT NOT NULL DEFAULT '',
  payload_json TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS observations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  market TEXT NOT NULL,
  symbol TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
"""


def default_db_path() -> Path:
    raw = os.environ.get("QUANTIT_FUNDAMENTALS_DB", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".quantit" / "fundamentals" / "fundamentals.sqlite3"


def default_export_dir() -> Path:
    raw = os.environ.get("QUANTIT_FUNDAMENTALS_EXPORT_DIR", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".quantit" / "fundamentals" / "exports"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class FundamentalsStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else default_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.executescript(SCHEMA)
            db.commit()

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=8, check_same_thread=False)
        db.row_factory = sqlite3.Row
        return db

    def set_meta(self, key: str, value: str) -> None:
        with _LOCK, closing(self.connect()) as db:
            db.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            db.commit()

    def meta(self) -> dict:
        with closing(self.connect()) as db:
            rows = {row["key"]: row["value"] for row in db.execute("SELECT key, value FROM meta")}
            total = db.execute("SELECT count(*) FROM snapshots").fetchone()[0]
        return {"last_refresh_at": rows.get("last_refresh_at"), "total": total, "last_error": rows.get("last_error")}

    def save_snapshot(self, snapshot: dict) -> dict:
        filing = snapshot.get("filing") or {}
        ticker = str(snapshot.get("ticker") or "").upper()
        now = utcnow().isoformat()
        with _LOCK, closing(self.connect()) as db:
            db.execute(
                """INSERT INTO snapshots(ticker, company, market, form, period, filing_date, accession,
                   edgar_url, payload_json, updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(ticker) DO UPDATE SET
                     company=excluded.company, market=excluded.market, form=excluded.form,
                     period=excluded.period, filing_date=excluded.filing_date, accession=excluded.accession,
                     edgar_url=excluded.edgar_url, payload_json=excluded.payload_json, updated_at=excluded.updated_at
                """,
                (
                    ticker,
                    snapshot.get("company") or "",
                    snapshot.get("market") or "US",
                    filing.get("form") or "",
                    filing.get("period"),
                    filing.get("filing_date"),
                    filing.get("accession") or "",
                    filing.get("edgar_url") or "",
                    json.dumps(snapshot, ensure_ascii=False),
                    now,
                ),
            )
            db.commit()
        self.set_meta("last_refresh_at", now)
        snapshot = dict(snapshot)
        snapshot["updated_at"] = now
        return snapshot

    def get(self, ticker: str) -> dict | None:
        with closing(self.connect()) as db:
            row = db.execute("SELECT payload_json, updated_at FROM snapshots WHERE ticker=?", (ticker.upper(),)).fetchone()
        if row is None:
            return None
        payload = json.loads(row["payload_json"])
        payload["updated_at"] = row["updated_at"]
        return payload

    def list_snapshots(self) -> list[dict]:
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT ticker, company, market, form, period, filing_date, accession, edgar_url, updated_at "
                "FROM snapshots ORDER BY updated_at DESC"
            ).fetchall()
        return [dict(row) for row in rows]

    def save_observation(self, market: str, symbol: str, payload: dict) -> dict:
        now = utcnow().isoformat()
        with _LOCK, closing(self.connect()) as db:
            db.execute(
                "INSERT INTO observations(market, symbol, payload_json, updated_at) VALUES(?,?,?,?)",
                (market.upper(), symbol, json.dumps(payload, ensure_ascii=False), now),
            )
            db.commit()
        payload = dict(payload)
        payload["updated_at"] = now
        return payload

    def latest_observation(self, market: str, symbol: str) -> dict | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT payload_json, updated_at FROM observations WHERE market=? AND symbol=? ORDER BY id DESC LIMIT 1",
                (market.upper(), symbol),
            ).fetchone()
        if row is None:
            return None
        payload = json.loads(row["payload_json"])
        payload["updated_at"] = row["updated_at"]
        return payload
