"""API routes for instrument company profile cards on the desk."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, Query

from quantit.data.instrument_profile import fetch_instrument_profile
from quantit.paper.books import venue_of


def attach_instrument_profile_routes(app: FastAPI, registry) -> None:
    @app.get("/api/v1/instrument/profile")
    def instrument_profile(
        market: str = Query(...),
        symbol: str = Query(...),
        refresh: int = Query(0, description="1 to bypass cache"),
    ):
        try:
            adapter = registry.get(venue_of(market))
        except Exception as exc:
            raise HTTPException(status_code=404, detail=f"未知市场: {market}") from exc
        try:
            inst = adapter.instrument(symbol)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            payload = fetch_instrument_profile(
                market,
                inst.symbol,
                name=inst.name,
                asset_class=inst.asset_class,
                use_cache=refresh != 1,
            )
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"公司资料拉取失败: {exc}") from exc
        # Prefer live instrument metadata when profile name is still a bare code.
        if not payload.get("name") or payload.get("name") == payload.get("symbol"):
            payload["name"] = inst.name
        payload["asset_class"] = inst.asset_class
        payload["currency"] = inst.currency
        return payload
