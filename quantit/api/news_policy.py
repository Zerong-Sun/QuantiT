"""News and policy archive API. GET handlers never fetch upstream sources."""

from __future__ import annotations

from typing import Literal, Optional

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from quantit.news_policy.classify import CATEGORIES, MARKETS
from quantit.news_policy.service import NewsPolicyWorker, refresh_news_policy
from quantit.news_policy.store import NewsPolicyStore

ALLOWED_DAYS = {0, 2, 7, 30}


class ManualItemIn(BaseModel):
    title: str = Field(min_length=1, max_length=400)
    summary: str = Field(default="", max_length=2000)
    category: Literal["policy", "macro", "market", "sector", "company"] = "market"
    market: Literal["US", "HK", "CN", "GLOBAL"] = "GLOBAL"
    symbols: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    source: str = Field(default="desk", max_length=80)
    url: str = Field(default="", max_length=500)
    published_at: Optional[str] = None


def attach_news_policy_routes(app: FastAPI, worker: NewsPolicyWorker | None = None) -> None:
    store = worker.store if worker is not None else NewsPolicyStore()

    @app.get("/api/v1/news-policy")
    def list_items(
        market: Optional[str] = Query(None),
        category: Optional[str] = Query(None),
        days: int = Query(7),
        symbol: str = Query("", max_length=20),
        q: str = Query("", max_length=100),
        limit: int = Query(50, ge=1, le=200),
    ):
        if market is not None and market not in MARKETS:
            raise HTTPException(422, "market must be US, HK, CN or GLOBAL")
        if category is not None and category not in CATEGORIES:
            raise HTTPException(422, "category must be policy, macro, market, sector or company")
        if days not in ALLOWED_DAYS:
            raise HTTPException(422, "days must be 0, 2, 7 or 30")
        items = store.query(
            market=market,
            category=category,
            days=days or None,
            symbol=symbol or None,
            q=q or None,
            limit=limit,
        )
        meta = store.meta()
        return {
            "items": items,
            "total": len(items) if len(items) < limit else store.count(
                market=market, category=category, days=days or None, symbol=symbol or None, q=q or None
            ),
            "limit": limit,
            "last_refresh_at": meta.get("last_refresh_at"),
            "sources": store.source_status(),
            "note": "公开订阅源定时或手动抓取后写入本地库。失败时保留已存条目，不会补造新闻。手工条目可单独记录研究备忘。",
        }

    @app.post("/api/v1/news-policy/refresh")
    def refresh():
        try:
            if worker is not None:
                return worker.refresh()
            return refresh_news_policy(store)
        except Exception as exc:
            # Refresh must never take down the desk; return diagnostics instead.
            meta = store.meta()
            return {
                "inserted": 0,
                "updated": 0,
                "updated_at": meta.get("last_refresh_at"),
                "sources": store.source_status(),
                "total": meta["total"],
                "error": str(exc)[:350],
            }

    @app.post("/api/v1/news-policy")
    def add_manual(body: ManualItemIn):
        try:
            return store.add_manual(
                title=body.title.strip(),
                summary=body.summary.strip(),
                category=body.category,
                market=body.market,
                symbols=body.symbols,
                tags=body.tags,
                source=body.source.strip() or "desk",
                url=body.url.strip(),
                published_at=body.published_at,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.delete("/api/v1/news-policy/{item_id}")
    def delete_manual(item_id: str):
        try:
            store.delete(item_id)
        except KeyError as exc:
            raise HTTPException(404, "条目不存在") from exc
        except ValueError as exc:
            raise HTTPException(400, "只能删除手工记录的新闻或政策条目") from exc
        return {"deleted": item_id}
