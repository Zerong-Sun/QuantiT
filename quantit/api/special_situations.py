"""Read-only special situations API. GET never fetches EDGAR."""

from __future__ import annotations

from typing import Optional

from fastapi import FastAPI, HTTPException, Query

from quantit.special_situations.audit import EMPTY_DAY_NOTE, READ_ONLY_NOTE
from quantit.special_situations.parse import CATEGORIES, STATUSES
from quantit.special_situations.service import SpecialSituationsWorker, refresh_special_situations
from quantit.special_situations.store import SpecialSituationsStore


def _open_store(worker: SpecialSituationsWorker | None) -> SpecialSituationsStore | None:
    try:
        if worker is not None:
            return worker.store
        return SpecialSituationsStore()
    except Exception:
        return None


def _empty_payload(error: str | None = None) -> dict:
    return {
        "scan_date": None,
        "daily_pick": None,
        "empty_reason": "尚未扫描。空库不会补造机会。",
        "opportunities": [],
        "total": 0,
        "last_scan_at": None,
        "note": READ_ONLY_NOTE,
        "empty_day_note": EMPTY_DAY_NOTE,
        "error": error,
    }


def attach_special_situations_routes(app: FastAPI, worker: SpecialSituationsWorker | None = None) -> None:
    @app.get("/api/v1/special-situations")
    def list_items(
        scan_date: Optional[str] = Query(None),
        category: Optional[str] = Query(None),
        status: Optional[str] = Query(None),
        limit: int = Query(100, ge=1, le=200),
    ):
        if category is not None and category not in CATEGORIES:
            raise HTTPException(422, "category must be odd_lot, merger_arb or forced_selling")
        if status is not None and status not in STATUSES:
            raise HTTPException(422, "status must be candidate, watching, expired or rejected")
        store = _open_store(worker)
        if store is None:
            return _empty_payload("特殊情形库暂不可用")
        try:
            digest = store.daily_digest(scan_date)
            items = store.query(
                scan_date=digest.get("scan_date"),
                category=category,
                status=status,
                limit=limit,
            )
        except Exception as exc:
            return _empty_payload(str(exc)[:350])
        return {
            "scan_date": digest.get("scan_date"),
            "daily_pick": digest.get("daily_pick"),
            "empty_reason": digest.get("empty_reason"),
            "opportunities": items,
            "total": len(items),
            "last_scan_at": (digest.get("meta") or {}).get("last_scan_at"),
            "run": digest.get("run"),
            "note": READ_ONLY_NOTE,
            "empty_day_note": EMPTY_DAY_NOTE,
        }

    @app.post("/api/v1/special-situations/refresh")
    def refresh():
        store = _open_store(worker)
        if store is None:
            return {**_empty_payload("特殊情形库暂不可用"), "opportunity_count": 0}
        try:
            if worker is not None:
                return worker.refresh()
            return refresh_special_situations(store)
        except Exception as exc:
            payload = store.daily_digest()
            return {
                "scan_date": payload.get("scan_date"),
                "daily_pick": payload.get("daily_pick"),
                "empty_reason": payload.get("empty_reason"),
                "opportunity_count": len(payload.get("opportunities") or []),
                "error": str(exc)[:350],
            }
