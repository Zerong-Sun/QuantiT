"""SQLite archive for news and policy items."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import threading
from urllib.parse import urlsplit, urlunsplit

from quantit.news_policy.classify import CATEGORIES, MARKETS
from quantit.news_policy.sources import NEWS_POLICY_SOURCES, safe_url

_LOCK = threading.Lock()
SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS items (
  id TEXT PRIMARY KEY,
  dedup_key TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '',
  category TEXT NOT NULL,
  market TEXT NOT NULL,
  symbols TEXT NOT NULL DEFAULT '[]',
  tags TEXT NOT NULL DEFAULT '[]',
  source TEXT NOT NULL DEFAULT '',
  url TEXT NOT NULL DEFAULT '',
  published_at TEXT,
  fetched_at TEXT NOT NULL,
  origin TEXT NOT NULL,
  content_hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_published ON items(published_at DESC, fetched_at DESC);
CREATE INDEX IF NOT EXISTS idx_items_market ON items(market);
CREATE INDEX IF NOT EXISTS idx_items_category ON items(category);
CREATE TABLE IF NOT EXISTS source_status (
  source_id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  url TEXT NOT NULL,
  market TEXT NOT NULL,
  fetched_at TEXT,
  error TEXT,
  item_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
"""


def default_db_path() -> Path:
    raw = os.environ.get("QUANTIT_NEWS_POLICY_DB", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".quantit" / "news" / "news_policy.sqlite3"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def canonical_url(url: str) -> str:
    safe = safe_url(url)
    if not safe:
        return ""
    parts = urlsplit(safe)
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, ""))


def content_hash(title: str, summary: str, source: str, published_at: str | None) -> str:
    payload = f"{title.strip()}\n{summary.strip()}\n{source.strip()}\n{published_at or ''}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _dedup_key(url: str, digest: str) -> str:
    canon = canonical_url(url)
    if canon:
        return "url:" + hashlib.sha256(canon.encode("utf-8")).hexdigest()
    return "hash:" + digest


def _item_id(dedup_key: str) -> str:
    return hashlib.sha256(dedup_key.encode("utf-8")).hexdigest()[:20]


def _as_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            parsed = [part.strip() for part in value.split(",") if part.strip()]
        value = parsed
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for item in value:
        text = str(item).strip()
        if text and text not in out:
            out.append(text)
    return out


def _row_to_item(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "summary": row["summary"],
        "category": row["category"],
        "market": row["market"],
        "symbols": json.loads(row["symbols"] or "[]"),
        "tags": json.loads(row["tags"] or "[]"),
        "source": row["source"],
        "url": row["url"],
        "published_at": row["published_at"],
        "fetched_at": row["fetched_at"],
        "origin": row["origin"],
    }


class NewsPolicyStore:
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

    def upsert(self, item: dict, fetched_at: str | None = None) -> dict:
        title = str(item.get("title") or "").strip()
        if not title:
            raise ValueError("title is required")
        category = str(item.get("category") or "market")
        market = str(item.get("market") or "GLOBAL")
        if category not in CATEGORIES:
            raise ValueError("invalid category")
        if market not in MARKETS:
            raise ValueError("invalid market")
        origin = str(item.get("origin") or "feed")
        if origin not in {"feed", "manual"}:
            raise ValueError("invalid origin")
        summary = str(item.get("summary") or "").strip()
        source = str(item.get("source") or "").strip()
        url = canonical_url(str(item.get("url") or ""))
        published_at = item.get("published_at") or None
        fetched = fetched_at or utcnow().isoformat()
        digest = content_hash(title, summary, source, published_at)
        key = _dedup_key(url, digest)
        item_id = _item_id(key)
        symbols = json.dumps(_as_list(item.get("symbols")), ensure_ascii=False)
        tags = json.dumps(_as_list(item.get("tags")), ensure_ascii=False)
        with _LOCK, closing(self.connect()) as db:
            existing = db.execute("SELECT id, origin FROM items WHERE dedup_key=?", (key,)).fetchone()
            if existing:
                keep_origin = existing["origin"] if existing["origin"] == "manual" else origin
                db.execute(
                    """UPDATE items SET title=?, summary=?, category=?, market=?, symbols=?, tags=?,
                       source=?, url=?, published_at=?, fetched_at=?, origin=?, content_hash=?
                       WHERE dedup_key=?""",
                    (title, summary, category, market, symbols, tags, source, url, published_at,
                     fetched, keep_origin, digest, key),
                )
                db.commit()
                return {"id": existing["id"], "inserted": False, "updated": True}
            db.execute(
                """INSERT INTO items(id, dedup_key, title, summary, category, market, symbols, tags,
                   source, url, published_at, fetched_at, origin, content_hash)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, key, title, summary, category, market, symbols, tags, source, url,
                 published_at, fetched, origin, digest),
            )
            db.commit()
            return {"id": item_id, "inserted": True, "updated": False}

    def add_manual(self, **fields) -> dict:
        payload = {**fields, "origin": "manual"}
        result = self.upsert(payload, fetched_at=fields.get("fetched_at"))
        item = self.get(result["id"])
        if item is None:
            raise RuntimeError("manual item was not stored")
        return item

    def get(self, item_id: str) -> dict | None:
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        return _row_to_item(row) if row else None

    def delete(self, item_id: str) -> None:
        with _LOCK, closing(self.connect()) as db:
            row = db.execute("SELECT origin FROM items WHERE id=?", (item_id,)).fetchone()
            if row is None:
                raise KeyError(item_id)
            if row["origin"] != "manual":
                raise ValueError("only manual items can be deleted")
            db.execute("DELETE FROM items WHERE id=?", (item_id,))
            db.commit()

    def query(
        self,
        *,
        market: str | None = None,
        category: str | None = None,
        days: int | None = None,
        symbol: str | None = None,
        q: str | None = None,
        limit: int = 50,
        now: datetime | None = None,
    ) -> list[dict]:
        clauses = ["1=1"]
        params: list = []
        if market:
            clauses.append("market=?")
            params.append(market)
        if category:
            clauses.append("category=?")
            params.append(category)
        if days:
            cutoff = ((now or utcnow()) - timedelta(days=days)).date().isoformat()
            clauses.append("substr(COALESCE(published_at, fetched_at), 1, 10) >= ?")
            params.append(cutoff)
        if symbol:
            clauses.append(
                "EXISTS (SELECT 1 FROM json_each(items.symbols) WHERE upper(json_each.value)=upper(?))"
            )
            params.append(symbol)
        if q:
            like = f"%{q}%"
            clauses.append("(title LIKE ? OR summary LIKE ? OR source LIKE ? OR tags LIKE ? OR symbols LIKE ?)")
            params.extend([like, like, like, like, like])
        sql = (
            "SELECT * FROM items WHERE "
            + " AND ".join(clauses)
            + " ORDER BY COALESCE(published_at, fetched_at) DESC, fetched_at DESC LIMIT ?"
        )
        params.append(max(1, min(int(limit), 500)))
        with closing(self.connect()) as db:
            rows = db.execute(sql, params).fetchall()
        return [_row_to_item(row) for row in rows]

    def count(self, **filters) -> int:
        filters = dict(filters)
        filters["limit"] = 500
        # Desk archives stay well below this cap; query() already applies filters.
        return len(self.query(**filters))

    def set_source_status(self, source_id: str, *, fetched_at: str | None, error: str | None, item_count: int) -> None:
        source = NEWS_POLICY_SOURCES[source_id]
        with _LOCK, closing(self.connect()) as db:
            db.execute(
                """INSERT INTO source_status(source_id, name, url, market, fetched_at, error, item_count)
                   VALUES (?,?,?,?,?,?,?)
                   ON CONFLICT(source_id) DO UPDATE SET
                     name=excluded.name, url=excluded.url, market=excluded.market,
                     fetched_at=COALESCE(excluded.fetched_at, source_status.fetched_at),
                     error=excluded.error, item_count=excluded.item_count""",
                (source_id, source["name"], source["url"], source["market"], fetched_at, error, item_count),
            )
            db.commit()

    def source_status(self) -> list[dict]:
        with closing(self.connect()) as db:
            rows = {row["source_id"]: dict(row) for row in db.execute("SELECT * FROM source_status")}
        result = []
        now = utcnow()
        for source_id, source in NEWS_POLICY_SOURCES.items():
            saved = rows.get(source_id, {})
            fetched_at = saved.get("fetched_at")
            stale = True
            if fetched_at:
                try:
                    stale = (now - datetime.fromisoformat(fetched_at)).total_seconds() > 3600
                except ValueError:
                    stale = True
            result.append(
                {
                    "id": source_id,
                    "name": source["name"],
                    "url": source["url"],
                    "market": source["market"],
                    "fetched_at": fetched_at,
                    "error": saved.get("error"),
                    "item_count": saved.get("item_count") or 0,
                    "stale": stale,
                }
            )
        return result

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
            total = db.execute("SELECT count(*) FROM items").fetchone()[0]
        return {
            "last_refresh_at": rows.get("last_refresh_at"),
            "last_refresh_ok": rows.get("last_refresh_ok"),
            "total": total,
        }
