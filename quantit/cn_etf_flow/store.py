"""SQLite archive for the T+1 ETF flow monitor. Independent of paper accounts."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import sqlite3
import threading

import numpy as np
import pandas as pd

_LOCK = threading.Lock()
SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  status TEXT NOT NULL,
  trade_date TEXT,
  behavior_code TEXT,
  error TEXT,
  note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS days (
  trade_date TEXT PRIMARY KEY,
  total_flow_yi REAL NOT NULL,
  flow_zscore REAL NOT NULL,
  behavior_code TEXT NOT NULL,
  behavior TEXT NOT NULL,
  buy_mgr_cnt INTEGER NOT NULL,
  buy_etf_cnt INTEGER NOT NULL,
  sell_mgr_cnt INTEGER NOT NULL,
  sell_etf_cnt INTEGER NOT NULL,
  max_buy_yi REAL NOT NULL,
  max_sell_yi REAL NOT NULL,
  hs300_ret1 REAL,
  hs300_ret20 REAL,
  core_amount_yi REAL,
  etf_count INTEGER NOT NULL,
  event_kept INTEGER NOT NULL DEFAULT 0,
  cooldown_active INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS flows (
  trade_date TEXT NOT NULL,
  code TEXT NOT NULL,
  name TEXT NOT NULL,
  manager TEXT NOT NULL,
  index_group TEXT NOT NULL,
  flow_yi REAL NOT NULL,
  close REAL,
  shares REAL,
  amount_yi REAL,
  sync_flag INTEGER NOT NULL,
  sync_side TEXT NOT NULL,
  PRIMARY KEY (trade_date, code)
);
CREATE TABLE IF NOT EXISTS shares (
  date TEXT NOT NULL,
  code TEXT NOT NULL,
  shares REAL NOT NULL,
  PRIMARY KEY (date, code)
);
CREATE TABLE IF NOT EXISTS adjustments (
  date TEXT NOT NULL,
  code TEXT NOT NULL,
  name TEXT NOT NULL,
  share_ratio REAL,
  price_ratio REAL,
  raw_flow_yi REAL,
  PRIMARY KEY (date, code)
);
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
"""

DAY_KEYS = (
    "trade_date", "total_flow_yi", "flow_zscore", "behavior_code", "behavior",
    "buy_mgr_cnt", "buy_etf_cnt", "sell_mgr_cnt", "sell_etf_cnt",
    "max_buy_yi", "max_sell_yi", "hs300_ret1", "hs300_ret20", "core_amount_yi",
    "etf_count", "event_kept", "cooldown_active",
)


def default_db_path() -> Path:
    raw = os.environ.get("QUANTIT_CN_ETF_FLOW_DB", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".quantit" / "cn_etf_flow" / "cn_etf_flow.sqlite3"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _run_id(started_at: str, status: str) -> str:
    return hashlib.sha256(f"{started_at}|{status}".encode("utf-8")).hexdigest()[:16]


class CnEtfFlowStore:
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

    def read_shares(self) -> pd.DataFrame:
        with closing(self.connect()) as db:
            rows = db.execute("SELECT date, code, shares FROM shares").fetchall()
        if not rows:
            return pd.DataFrame(columns=["date", "code", "shares"])
        return pd.DataFrame([dict(row) for row in rows])

    def record_run(self, *, started_at: str, finished_at: str, status: str,
                   trade_date: str | None = None, behavior_code: str | None = None,
                   error: str | None = None, note: str = "") -> None:
        run_id = _run_id(started_at, status + (trade_date or ""))
        with _LOCK, closing(self.connect()) as db:
            db.execute(
                """INSERT INTO runs(id, started_at, finished_at, status, trade_date, behavior_code, error, note)
                   VALUES (?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                     finished_at=excluded.finished_at, status=excluded.status, trade_date=excluded.trade_date,
                     behavior_code=excluded.behavior_code, error=excluded.error, note=excluded.note""",
                (run_id, started_at, finished_at, status, trade_date, behavior_code, error, note),
            )
            db.execute(
                "INSERT INTO meta(key, value) VALUES('last_sync_at', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (finished_at,),
            )
            db.execute(
                "INSERT INTO meta(key, value) VALUES('last_status', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (status,),
            )
            db.execute(
                "INSERT INTO meta(key, value) VALUES('last_error', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (error or "",),
            )
            db.commit()

    def save_success(self, *, started_at: str, finished_at: str, days: list[dict], flows: list[dict],
                     shares: pd.DataFrame, adjustments: list[dict], note: str = "") -> None:
        latest = days[-1]["trade_date"] if days else None
        behavior = days[-1]["behavior_code"] if days else None
        run_id = _run_id(started_at, "ok" + (latest or ""))
        with _LOCK, closing(self.connect()) as db:
            db.execute("DELETE FROM days")
            db.execute("DELETE FROM flows")
            db.execute("DELETE FROM adjustments")
            db.executemany(
                f"INSERT INTO days({', '.join(DAY_KEYS)}) VALUES ({', '.join('?' for _ in DAY_KEYS)})",
                [tuple(_cell(row.get(key)) for key in DAY_KEYS) for row in days],
            )
            db.executemany(
                """INSERT INTO flows(trade_date, code, name, manager, index_group, flow_yi, close, shares,
                   amount_yi, sync_flag, sync_side) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                [
                    (row["trade_date"], row["code"], row["name"], row["manager"], row["index_group"],
                     row["flow_yi"], row.get("close"), row.get("shares"), row.get("amount_yi"),
                     1 if row.get("sync_flag") else 0, row.get("sync_side") or "none")
                    for row in flows
                ],
            )
            if shares is not None and not shares.empty:
                db.executemany(
                    """INSERT INTO shares(date, code, shares) VALUES (?,?,?)
                       ON CONFLICT(date, code) DO UPDATE SET shares=excluded.shares""",
                    [
                        (str(rec.date), str(rec.code).zfill(6), float(rec.shares))
                        for rec in shares[["date", "code", "shares"]].itertuples(index=False)
                        if pd.notna(rec.shares)
                    ],
                )
            db.executemany(
                """INSERT INTO adjustments(date, code, name, share_ratio, price_ratio, raw_flow_yi)
                   VALUES (?,?,?,?,?,?)""",
                [
                    (row["date"], row["code"], row["name"], row.get("share_ratio"), row.get("price_ratio"), row.get("raw_flow_yi"))
                    for row in adjustments
                ],
            )
            db.execute(
                """INSERT INTO runs(id, started_at, finished_at, status, trade_date, behavior_code, error, note)
                   VALUES (?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET finished_at=excluded.finished_at, status=excluded.status,
                     trade_date=excluded.trade_date, behavior_code=excluded.behavior_code, note=excluded.note, error=NULL""",
                (run_id, started_at, finished_at, "ok", latest, behavior, None, note),
            )
            for key, value in {
                "last_sync_at": finished_at,
                "last_status": "ok",
                "last_error": "",
                "last_trade_date": latest or "",
            }.items():
                db.execute(
                    "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, value),
                )
            db.commit()

    def meta(self) -> dict:
        with closing(self.connect()) as db:
            rows = {row["key"]: row["value"] for row in db.execute("SELECT key, value FROM meta")}
            day_count = db.execute("SELECT count(*) FROM days").fetchone()[0]
        return {**rows, "day_count": day_count}

    def latest_day(self) -> dict | None:
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM days ORDER BY trade_date DESC LIMIT 1").fetchone()
        return _day(row) if row else None

    def events(self, limit: int = 60) -> list[dict]:
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT * FROM days WHERE behavior_code != 'normal' ORDER BY trade_date DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [_day(row) for row in rows]

    def flows_for(self, trade_date: str) -> list[dict]:
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT * FROM flows WHERE trade_date=? ORDER BY code",
                (trade_date,),
            ).fetchall()
        return [_flow(row) for row in rows]

    def adjustments(self) -> list[dict]:
        with closing(self.connect()) as db:
            rows = db.execute("SELECT * FROM adjustments ORDER BY date, code").fetchall()
        return [dict(row) for row in rows]


def _cell(value):
    if isinstance(value, (bool, np_bool())):
        return int(value)
    if value is None or (isinstance(value, float) and np_is_nan(value)):
        return None
    return value


def np_bool():
    return np.bool_


def np_is_nan(value) -> bool:
    try:
        return bool(np.isnan(value))
    except TypeError:
        return False


def _day(row: sqlite3.Row) -> dict:
    payload = {key: row[key] for key in DAY_KEYS}
    payload["event_kept"] = bool(payload["event_kept"])
    payload["cooldown_active"] = bool(payload["cooldown_active"])
    return payload


def _flow(row: sqlite3.Row) -> dict:
    payload = dict(row)
    payload["sync_flag"] = bool(payload["sync_flag"])
    return payload
