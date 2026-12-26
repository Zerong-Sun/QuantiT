"""Read-only runtime role and news overlay API."""

from __future__ import annotations

from fastapi import FastAPI, Query

from quantit.ops.runtime import build_runtime_status


def attach_runtime_routes(app: FastAPI, runner=None) -> None:
    @app.get("/api/v1/runtime-status")
    def runtime_status(news_limit: int = Query(8, ge=1, le=20)):
        snapshot = None
        if runner is not None:
            try:
                snapshot = runner.snapshot()
            except Exception:
                snapshot = None
        return build_runtime_status(runner_snapshot=snapshot, news_limit=news_limit)
