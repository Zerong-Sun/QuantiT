"""Serialized special-situation refresh. Failures stay isolated from trading."""

from __future__ import annotations

from datetime import datetime
import logging
import threading

from quantit.special_situations.scanner import run_scan
from quantit.special_situations.store import SpecialSituationsStore, utcnow

LOG = logging.getLogger(__name__)
_REFRESH_LOCK = threading.Lock()


def refresh_special_situations(
    store: SpecialSituationsStore | None = None,
    *,
    filings=None,
    quotes=None,
    fetch=None,
    quote_lookup=None,
    scan_date: str | None = None,
    now: datetime | None = None,
) -> dict:
    store = store or SpecialSituationsStore()
    now = now or utcnow()
    result = run_scan(
        scan_date=scan_date,
        filings=filings,
        quotes=quotes,
        fetch=fetch,
        quote_lookup=quote_lookup,
        now=now,
    )
    store.record_scan(result, result["opportunities"])
    digest = store.daily_digest(result["scan_date"])
    return {
        "scan_date": result["scan_date"],
        "updated_at": result["finished_at"],
        "status": result["status"],
        "filing_count": result["filing_count"],
        "opportunity_count": result["opportunity_count"],
        "daily_pick": digest["daily_pick"],
        "empty_reason": digest["empty_reason"],
        "errors": result["errors"],
        "notes": result["notes"],
        "edgartools": result["edgartools"],
        "user_agent_configured": result["user_agent_configured"],
    }


class SpecialSituationsWorker:
    def __init__(self, store: SpecialSituationsStore | None = None) -> None:
        self.store = store or SpecialSituationsStore()
        self.lock = threading.Lock()

    def refresh(self, **kwargs) -> dict:
        if not self.lock.acquire(blocking=False):
            digest = self.store.daily_digest()
            return {
                "busy": True,
                "scan_date": digest.get("scan_date"),
                "daily_pick": digest.get("daily_pick"),
                "empty_reason": digest.get("empty_reason"),
                "opportunity_count": len(digest.get("opportunities") or []),
            }
        try:
            return refresh_special_situations(self.store, **kwargs)
        finally:
            self.lock.release()
