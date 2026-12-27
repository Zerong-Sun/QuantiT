"""SQLite archive for special-situation scans. Independent of paper accounts."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import threading

from quantit.special_situations.audit import AUDIT_KEYS, EMPTY_DAY_NOTE, audit_complete
from quantit.special_situations.parse import CATEGORIES, STATUSES, is_sec_url

_LOCK = threading.Lock()
SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS scan_runs (
  id TEXT PRIMARY KEY,
  scan_date TEXT NOT NULL,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  status TEXT NOT NULL,
  daily_pick_id TEXT,
  empty_reason TEXT,
  filing_count INTEGER NOT NULL DEFAULT 0,
  opportunity_count INTEGER NOT NULL DEFAULT 0,
  notes TEXT NOT NULL DEFAULT '',
  error TEXT
);
CREATE INDEX IF NOT EXISTS idx_scan_runs_date ON scan_runs(scan_date DESC, started_at DESC);
CREATE TABLE IF NOT EXISTS opportunities (
  id TEXT PRIMARY KEY,
  scan_run_id TEXT NOT NULL,
  scan_date TEXT NOT NULL,
  category TEXT NOT NULL,
  ticker TEXT NOT NULL DEFAULT '',
  company TEXT NOT NULL DEFAULT '',
  filing_type TEXT NOT NULL DEFAULT '',
  filing_date TEXT,
  source_url TEXT NOT NULL DEFAULT '',
  deadline TEXT,
  expected_close TEXT,
  market_price REAL,
  offer_or_target_price REAL,
  gross_spread_pct REAL,
  estimated_friction_usd REAL,
  net_spread_pct REAL,
  net_spread_note TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL,
  is_daily_pick INTEGER NOT NULL DEFAULT 0,
  audit_json TEXT NOT NULL,
  extras_json TEXT NOT NULL DEFAULT '{}',
  UNIQUE(scan_date, source_url, category, ticker)
);
CREATE INDEX IF NOT EXISTS idx_opp_scan ON opportunities(scan_date DESC, category, status);
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
"""


def default_db_path() -> Path:
    raw = os.environ.get("QUANTIT_SPECIAL_SITUATIONS_DB", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".quantit" / "special_situations" / "special_situations.sqlite3"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def opportunity_id(scan_date: str, category: str, source_url: str, ticker: str) -> str:
    payload = f"{scan_date}|{category}|{source_url}|{ticker}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]


def scan_run_id(scan_date: str, started_at: str) -> str:
    return hashlib.sha256(f"{scan_date}|{started_at}".encode("utf-8")).hexdigest()[:16]


def _row_to_opportunity(row: sqlite3.Row) -> dict:
    extras = json.loads(row["extras_json"] or "{}")
    audit = json.loads(row["audit_json"] or "{}")
    return {
        "id": row["id"],
        "scan_run_id": row["scan_run_id"],
        "scan_date": row["scan_date"],
        "category": row["category"],
        "ticker": row["ticker"],
        "company": row["company"],
        "filing_type": row["filing_type"],
        "filing_date": row["filing_date"],
        "source_url": row["source_url"],
        "deadline": row["deadline"],
        "expected_close": row["expected_close"],
        "market_price": row["market_price"],
        "offer_or_target_price": row["offer_or_target_price"],
        "gross_spread_pct": row["gross_spread_pct"],
        "estimated_friction_usd": row["estimated_friction_usd"],
        "net_spread_pct": row["net_spread_pct"],
        "net_spread_note": row["net_spread_note"],
        "status": row["status"],
        "is_daily_pick": bool(row["is_daily_pick"]),
        "audit": audit,
        "extracted": extras.get("extracted") or {},
        "extras": extras,
    }


class SpecialSituationsStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else default_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.executescript(SCHEMA)
            db.commit()

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=8, check_same_thread=False)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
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
            total = db.execute("SELECT count(*) FROM opportunities").fetchone()[0]
            scans = db.execute("SELECT count(*) FROM scan_runs").fetchone()[0]
        return {
            "last_scan_at": rows.get("last_scan_at"),
            "last_scan_ok": rows.get("last_scan_ok"),
            "last_scan_date": rows.get("last_scan_date"),
            "total": total,
            "scan_count": scans,
        }

    def record_scan(self, run: dict, opportunities: list[dict]) -> dict:
        scan_date = run["scan_date"]
        started_at = run["started_at"]
        run_id = run.get("id") or scan_run_id(scan_date, started_at)
        stored = []
        with _LOCK, closing(self.connect()) as db:
            db.execute("DELETE FROM opportunities WHERE scan_date=?", (scan_date,))
            db.execute(
                """INSERT INTO scan_runs(id, scan_date, started_at, finished_at, status, daily_pick_id,
                   empty_reason, filing_count, opportunity_count, notes, error)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                     finished_at=excluded.finished_at, status=excluded.status,
                     daily_pick_id=excluded.daily_pick_id, empty_reason=excluded.empty_reason,
                     filing_count=excluded.filing_count, opportunity_count=excluded.opportunity_count,
                     notes=excluded.notes, error=excluded.error""",
                (
                    run_id, scan_date, started_at, run.get("finished_at"), run.get("status") or "ok",
                    run.get("daily_pick_id"), run.get("empty_reason"), int(run.get("filing_count") or 0),
                    len(opportunities), run.get("notes") or "", run.get("error"),
                ),
            )
            for item in opportunities:
                stored.append(self._insert_opportunity(db, run_id, item))
            db.commit()
        self.set_meta("last_scan_at", run.get("finished_at") or started_at)
        self.set_meta("last_scan_ok", "1" if (run.get("status") or "ok") == "ok" else "0")
        self.set_meta("last_scan_date", scan_date)
        return {"id": run_id, "opportunities": stored}

    def _insert_opportunity(self, db: sqlite3.Connection, run_id: str, item: dict) -> dict:
        category = str(item.get("category") or "")
        status = str(item.get("status") or "")
        if category not in CATEGORIES:
            raise ValueError("invalid category")
        if status not in STATUSES:
            raise ValueError("invalid status")
        audit = item.get("audit") or {}
        if not audit_complete(audit):
            raise ValueError("six-question audit is required")
        source_url = str(item.get("source_url") or "")
        ticker = str(item.get("ticker") or "").strip().upper()
        scan_date = str(item.get("scan_date") or "")
        item_id = item.get("id") or opportunity_id(scan_date, category, source_url, ticker)
        extras = {
            "extracted": item.get("extracted") or {},
            "shares": item.get("shares"),
            "net_spread_usd": item.get("net_spread_usd"),
        }
        db.execute(
            """INSERT INTO opportunities(
                 id, scan_run_id, scan_date, category, ticker, company, filing_type, filing_date,
                 source_url, deadline, expected_close, market_price, offer_or_target_price,
                 gross_spread_pct, estimated_friction_usd, net_spread_pct, net_spread_note,
                 status, is_daily_pick, audit_json, extras_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                item_id, run_id, scan_date, category, ticker, str(item.get("company") or ""),
                str(item.get("filing_type") or ""), item.get("filing_date"), source_url,
                item.get("deadline"), item.get("expected_close"), item.get("market_price"),
                item.get("offer_or_target_price"), item.get("gross_spread_pct"),
                item.get("estimated_friction_usd"), item.get("net_spread_pct"),
                str(item.get("net_spread_note") or ""), status, int(bool(item.get("is_daily_pick"))),
                json.dumps({key: audit[key] for key in AUDIT_KEYS}, ensure_ascii=False),
                json.dumps(extras, ensure_ascii=False),
            ),
        )
        saved = dict(item)
        saved["id"] = item_id
        saved["scan_run_id"] = run_id
        return saved

    def latest_scan(self, scan_date: str | None = None) -> dict | None:
        with closing(self.connect()) as db:
            if scan_date:
                row = db.execute(
                    "SELECT * FROM scan_runs WHERE scan_date=? ORDER BY started_at DESC LIMIT 1",
                    (scan_date,),
                ).fetchone()
            else:
                row = db.execute("SELECT * FROM scan_runs ORDER BY scan_date DESC, started_at DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def query(
        self,
        *,
        scan_date: str | None = None,
        category: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict]:
        clauses = ["1=1"]
        params: list = []
        if scan_date:
            clauses.append("scan_date=?")
            params.append(scan_date)
        if category:
            clauses.append("category=?")
            params.append(category)
        if status:
            clauses.append("status=?")
            params.append(status)
        sql = (
            "SELECT * FROM opportunities WHERE "
            + " AND ".join(clauses)
            + " ORDER BY is_daily_pick DESC, scan_date DESC, ticker LIMIT ?"
        )
        params.append(max(1, min(int(limit), 500)))
        with closing(self.connect()) as db:
            rows = db.execute(sql, params).fetchall()
        return [_row_to_opportunity(row) for row in rows]

    def daily_digest(self, scan_date: str | None = None) -> dict:
        run = self.latest_scan(scan_date)
        date = scan_date or (run["scan_date"] if run else None)
        items = self.query(scan_date=date, limit=200) if date else []
        pick = next((row for row in items if row["is_daily_pick"]), None)
        empty_reason = None
        if run and not pick:
            empty_reason = run.get("empty_reason") or EMPTY_DAY_NOTE
        elif not run:
            empty_reason = "尚未扫描。空库不会补造机会。"
        return {
            "scan_date": date,
            "daily_pick": pick,
            "empty_reason": empty_reason if pick is None else None,
            "opportunities": items,
            "run": run,
            "meta": self.meta(),
        }


def validate_opportunity_payload(item: dict) -> None:
    if item.get("category") not in CATEGORIES:
        raise ValueError("invalid category")
    if item.get("status") not in STATUSES:
        raise ValueError("invalid status")
    if not audit_complete(item.get("audit")):
        raise ValueError("six-question audit is required")
    if item.get("is_daily_pick") and not is_sec_url(str(item.get("source_url") or "")):
        raise ValueError("daily pick requires a SEC source_url")
