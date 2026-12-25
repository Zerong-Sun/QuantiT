"""Refresh public feeds into the news and policy archive. Failures stay isolated."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import threading

from quantit.news_policy.sources import NEWS_POLICY_SOURCES, fetch_bytes, parse_feed
from quantit.news_policy.store import NewsPolicyStore, utcnow

LOG = logging.getLogger(__name__)


def refresh_news_policy(store: NewsPolicyStore | None = None, fetch=None, now: datetime | None = None) -> dict:
    store = store or NewsPolicyStore()
    fetch = fetch or fetch_bytes
    now = now or utcnow()
    stamp = now.isoformat()
    inserted = updated = 0
    sources = []
    for source_id, source in NEWS_POLICY_SOURCES.items():
        status = {
            "id": source_id,
            "name": source["name"],
            "url": source["url"],
            "market": source["market"],
            "fetched_at": None,
            "error": None,
            "item_count": 0,
        }
        try:
            payload = fetch(source["url"])
            items = parse_feed(payload, source, now=now)
            for item in items:
                result = store.upsert(item, fetched_at=stamp)
                inserted += int(result["inserted"])
                updated += int(result["updated"])
            status["fetched_at"] = stamp
            status["item_count"] = len(items)
            store.set_source_status(source_id, fetched_at=stamp, error=None, item_count=len(items))
        except Exception as exc:
            status["error"] = str(exc)[:350]
            store.set_source_status(source_id, fetched_at=None, error=status["error"], item_count=0)
            LOG.warning("News policy source %s failed: %s", source_id, status["error"])
        sources.append(status)
    store.set_meta("last_refresh_at", stamp)
    store.set_meta("last_refresh_ok", "1" if any(not s["error"] for s in sources) else "0")
    return {
        "inserted": inserted,
        "updated": updated,
        "updated_at": stamp,
        "sources": sources,
        "total": store.meta()["total"],
    }


class NewsPolicyWorker:
    def __init__(self, store: NewsPolicyStore | None = None, interval_sec: float = 900) -> None:
        self.store = store or NewsPolicyStore()
        self.interval_sec = interval_sec
        self.stop_event = threading.Event()
        self.wake = threading.Event()
        self.thread: threading.Thread | None = None
        self.lock = threading.Lock()

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._loop, name="news-policy", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=2)

    def refresh(self) -> dict:
        if not self.lock.acquire(blocking=False):
            return {"inserted": 0, "updated": 0, "updated_at": self.store.meta().get("last_refresh_at"),
                    "sources": self.store.source_status(), "total": self.store.meta()["total"], "busy": True}
        try:
            return refresh_news_policy(self.store)
        finally:
            self.lock.release()

    def _loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                self.refresh()
            except Exception:
                LOG.exception("News policy refresh failed")
            self.wake.wait(self.interval_sec)
            self.wake.clear()
