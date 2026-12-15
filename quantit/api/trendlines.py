"""Trendline and index chart API routes."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from quantit.analysis.trendlines import catalog_payload, compute_selection
from quantit.data.indices import fetch_index_bars, list_indices
from quantit.paper.books import venue_of


class TrendlineComputeIn(BaseModel):
    market: str = "us"
    symbol: str
    interval: str = "1d"
    start: str = ""
    end: str = ""
    selection: List[Dict[str, Any]] = Field(default_factory=list)


def _bars_frame(adapter, symbol: str, interval: str, start: str, end: str) -> pd.DataFrame:
    end_ts = pd.Timestamp(end) if end else pd.Timestamp.utcnow()
    if start:
        start_ts = pd.Timestamp(start)
    elif interval == "1d":
        start_ts = pd.Timestamp("2000-01-01")
    else:
        start_ts = end_ts - pd.Timedelta(days=365)
    try:
        return adapter.fetch_bars(symbol, interval, start_ts, end_ts)
    except ValueError:
        if interval != "1d" or start or end:
            raise
        from quantit.api.watchlist_signals import saved_bars
        df, _ = saved_bars(adapter, adapter.normalize_symbol(symbol))
        if df is None:
            raise
        df.attrs["saved"] = True
        return df


def attach_trendline_routes(app: FastAPI, registry) -> None:
    @app.get("/api/v1/trendlines/catalog")
    def trendline_catalog():
        return catalog_payload()

    @app.post("/api/v1/trendlines/compute")
    def trendline_compute(body: TrendlineComputeIn):
        try:
            adapter = registry.get(venue_of(body.market))
        except Exception as exc:
            raise HTTPException(status_code=404, detail=f"未知市场: {body.market}") from exc
        try:
            df = _bars_frame(adapter, body.symbol, body.interval, body.start, body.end)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if df is None or df.empty:
            raise HTTPException(status_code=404, detail="无K线数据")
        selection = body.selection
        if not selection:
            catalog = catalog_payload()
            selection = [
                {
                    "id": item["id"],
                    "params": {p["key"]: p["default"] for p in item.get("params", [])},
                }
                for item in catalog["indicators"]
                if item["id"] in catalog["default_selection"]
            ]
        result = compute_selection(df, selection, interval=body.interval)
        if df.attrs.get("hourly_saved"):
            result.setdefault("warnings", []).append("小时行情更新失败，使用本地记录至 " + df.attrs["through"])
        if df.attrs.get("saved"):
            result.setdefault("warnings", []).append(f"使用已保存日线，截至 {df.index[-1].date()}")
        result["market"] = body.market
        result["symbol"] = body.symbol
        result["interval"] = body.interval
        result["bar_count"] = int(len(df))
        return result

    @app.get("/api/v1/trendlines/compute")
    def trendline_compute_get(
        market: str = "us",
        symbol: str = Query(...),
        interval: str = "1d",
        start: str = "",
        end: str = "",
        selection: str = Query(default="", description="JSON list of {id, params}"),
    ):
        try:
            parsed = json.loads(selection) if selection.strip() else []
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=422, detail=f"selection 不是合法 JSON: {exc}") from exc
        return trendline_compute(
            TrendlineComputeIn(
                market=market,
                symbol=symbol,
                interval=interval,
                start=start,
                end=end,
                selection=parsed,
            )
        )

    @app.get("/api/v1/indices")
    def indices():
        rows = []
        for item in list_indices():
            rows.append(item)
        return {"indices": rows, "note": "优先使用指数本身；不足时才用 ETF，并在响应中标明。不会补造停牌或缺失价格。"}

    @app.get("/api/v1/indices/{index_id}/bars")
    def index_bars(
        index_id: str,
        start: str = Query(default="2000-01-01"),
        end: str = Query(default=""),
    ):
        try:
            payload = fetch_index_bars(index_id, start=start, end=end or None)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"未知指数: {index_id}") from exc
        return payload

    @app.post("/api/v1/indices/{index_id}/trendlines")
    def index_trendlines(index_id: str, body: Optional[Dict[str, Any]] = None):
        body = body or {}
        start = str(body.get("start") or "2000-01-01")
        end = str(body.get("end") or "")
        selection = body.get("selection") or []
        try:
            payload = fetch_index_bars(index_id, start=start, end=end or None)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"未知指数: {index_id}") from exc
        bars = payload.get("bars") or []
        if not bars:
            return {
                **payload,
                "series": [],
                "crosses": [],
                "warnings": payload.get("notes") or ["无K线"],
            }
        df = pd.DataFrame(bars)
        df["time"] = pd.to_datetime(df["time"])
        df = df.set_index("time")
        if not selection:
            catalog = catalog_payload()
            selection = [
                {
                    "id": item["id"],
                    "params": {p["key"]: p["default"] for p in item.get("params", [])},
                }
                for item in catalog["indicators"]
                if item["id"] in catalog["default_selection"]
            ]
        computed = compute_selection(df, selection, interval="1d")
        return {**payload, **computed}
