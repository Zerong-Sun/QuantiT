"""Read-only T+1 ETF flow API. GET never contacts an exchange."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, Query

from quantit.cn_etf_flow.catalog import EMPTY_REASON, READ_ONLY_NOTE, SOURCE_NOTE
from quantit.cn_etf_flow.service import snapshot, sync_flow
from quantit.cn_etf_flow.store import CnEtfFlowStore


def _open_store(store: CnEtfFlowStore | None) -> CnEtfFlowStore | None:
    try:
        return store if store is not None else CnEtfFlowStore()
    except Exception:
        return None


def _empty(error: str | None = None) -> dict:
    return {
        "synced": False,
        "flows_known": False,
        "empty_reason": EMPTY_REASON,
        "latest": None,
        "etfs": [],
        "events": [],
        "adjustments": [],
        "last_sync_at": None,
        "last_status": None,
        "last_error": error,
        "akshare_installed": False,
        "note": READ_ONLY_NOTE,
        "source_note": SOURCE_NOTE,
        "attribution": "XH-Mushi/national-team-etf-monitor",
        "error": error,
    }


def attach_cn_etf_flow_routes(app: FastAPI, store: CnEtfFlowStore | None = None) -> None:
    @app.get("/api/v1/cn-etf-flow")
    def current(limit: int = Query(60, ge=1, le=200)):
        opened = _open_store(store)
        if opened is None:
            return _empty("宽基 ETF 份额库暂不可用")
        try:
            return snapshot(opened, event_limit=limit)
        except Exception as exc:
            return _empty(str(exc)[:350])

    @app.post("/api/v1/cn-etf-flow/sync")
    def sync_now():
        opened = _open_store(store)
        if opened is None:
            return {**_empty("宽基 ETF 份额库暂不可用"), "status": "unavailable", "busy": False}
        try:
            return sync_flow(opened)
        except Exception as exc:
            payload = snapshot(opened)
            payload.update(status="error", error=str(exc)[:350], busy=False)
            return payload

    @app.get("/api/v1/cn-etf-flow/events")
    def events(limit: int = Query(60, ge=1, le=200)):
        opened = _open_store(store)
        if opened is None:
            raise HTTPException(503, "宽基 ETF 份额库暂不可用")
        return {"events": snapshot(opened, event_limit=limit)["events"], "note": READ_ONLY_NOTE}
