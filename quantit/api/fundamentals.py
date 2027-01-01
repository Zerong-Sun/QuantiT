"""Read-only fundamentals API. GET never fetches EDGAR."""

from __future__ import annotations

from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse

from quantit.fundamentals.akshare_obs import observe_cn_hk
from quantit.fundamentals.notes import EMPTY_NOTE, READ_ONLY_NOTE
from quantit.fundamentals.service import export_workbook_for, local_greeks_sample, package_view, refresh_ticker
from quantit.fundamentals.store import FundamentalsStore


def _open_store() -> FundamentalsStore | None:
    try:
        return FundamentalsStore()
    except Exception:
        return None


def attach_fundamentals_routes(app: FastAPI) -> None:
    @app.get("/api/v1/fundamentals")
    def list_items():
        store = _open_store()
        if store is None:
            return {"items": [], "total": 0, "note": READ_ONLY_NOTE, "empty_reason": "基本面库暂不可用", "error": "store"}
        items = store.list_snapshots()
        meta = store.meta()
        return {
            "items": items,
            "total": len(items),
            "last_refresh_at": meta.get("last_refresh_at"),
            "note": READ_ONLY_NOTE,
            "empty_reason": None if items else EMPTY_NOTE,
        }

    @app.get("/api/v1/fundamentals/greeks-note")
    def greeks_note():
        return local_greeks_sample()

    @app.get("/api/v1/fundamentals/observe")
    def observe(market: str = Query(...), symbol: str = Query(...)):
        payload = observe_cn_hk(market, symbol)
        store = _open_store()
        if store is not None and payload.get("ok"):
            store.save_observation(market, symbol, payload)
        payload["note_readonly"] = READ_ONLY_NOTE
        return payload

    @app.get("/api/v1/fundamentals/{ticker}")
    def show_item(ticker: str):
        store = _open_store()
        if store is None:
            return package_view(None)
        return package_view(store.get(ticker))

    @app.post("/api/v1/fundamentals/refresh")
    def refresh(ticker: str = Query(..., min_length=1)):
        store = _open_store()
        if store is None:
            return {**package_view(None), "error": "基本面库暂不可用", "refreshed": False}
        return refresh_ticker(ticker, store)

    @app.get("/api/v1/fundamentals/{ticker}/workbook")
    def workbook(ticker: str):
        store = _open_store()
        if store is None:
            raise HTTPException(503, "基本面库暂不可用")
        result = export_workbook_for(ticker, store)
        if not result.get("path"):
            raise HTTPException(404, result.get("error") or EMPTY_NOTE)
        return FileResponse(
            result["path"],
            filename=f"{ticker.upper()}_valuation.xlsx",
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
