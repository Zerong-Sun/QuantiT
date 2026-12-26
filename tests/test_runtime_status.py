"""Read-only runtime roles, documented reminders, and news overlay."""

from datetime import datetime, timezone
import json
from pathlib import Path

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from quantit.api.runtime_status import attach_runtime_routes
from quantit.news_policy.store import NewsPolicyStore
from quantit.ops.runtime import (
    AUTO_JOBS,
    REMINDER_JOBS,
    ROLE_AUTO,
    ROLE_REMINDER,
    build_runtime_status,
)
from quantit.research.strategy_lab.paper import WATCH


def test_documented_jobs_cover_launchd_and_reminders():
    assert {job["id"] for job in AUTO_JOBS} == {
        "com.quantit.paper",
        "com.quantit.history",
        "com.quantit.hk-auto",
        "com.quantit.us-auto",
        "com.quantit.strategy-paper",
    }
    assert len(REMINDER_JOBS) == 8
    assert all(job["times"] for job in REMINDER_JOBS)
    names = {job["name"] for job in REMINDER_JOBS}
    assert "月度重点跟踪" in names
    assert "港股开盘提醒" in names
    assert "美股收盘前提醒" in names
    noon = next(job for job in REMINDER_JOBS if job["id"] == "special-events")
    assert noon["name"] == "特殊与重大事件汇报"
    assert noon["times"] == ("每日 12:00",)
    assert noon["cron"] == "0 12 * * *"
    assert "不写账户" in noon["purpose"]
    assert "不改策略参数" in noon["purpose"]


def test_missing_local_books_are_reported_honestly(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTIT_HOME", str(tmp_path))
    monkeypatch.setenv("QUANTIT_NEWS_POLICY_DB", str(tmp_path / "missing-news.sqlite3"))
    monkeypatch.delenv("QUANTIT_HISTORY_ROOT", raising=False)
    payload = build_runtime_status(root=tmp_path)
    assert payload["news"]["empty"] is True
    assert payload["news"]["items"] == []
    assert "不进入策略" in payload["news"]["note"]
    desk = [row for row in payload["strategies"] if row["family"] == "desk"]
    assert {row["id"] for row in desk} >= {"us", "hk", "cn", "us_book"}
    us = next(row for row in desk if row["id"] == "us")
    assert us["role"] == ROLE_AUTO
    assert us["return"]["equity"] is None
    assert us["return"]["valuation_complete"] is False
    book = next(row for row in desk if row["id"] == "us_book")
    assert book["role"] == "manual"
    paper = [row for row in payload["strategies"] if row["id"] in WATCH]
    assert len(paper) == 6
    assert all(row["return"]["kind"] == "forward_paper" for row in paper)
    assert all(row["return"]["equity"] is None for row in paper)
    reminders = payload["reminders"]
    assert all(row["role"] == ROLE_REMINDER and row["writes_accounts"] is False for row in reminders)
    assert all(row["return"]["kind"] == "none" for row in reminders)
    isolated = next(row for row in payload["strategies"] if row["id"] == "cl")
    assert isolated["role"] == "isolated"
    assert isolated["writes_accounts"] is False


def test_snapshots_keep_return_kinds_separate(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTIT_HOME", str(tmp_path))
    monkeypatch.setenv("QUANTIT_NEWS_POLICY_DB", str(tmp_path / "news.sqlite3"))
    history = tmp_path / "history" / "2026-07-01"
    history.mkdir(parents=True)
    (history / "report.json").write_text(json.dumps({
        "updated_at": "2026-12-18T00:00:00+00:00",
        "strategies": [{
            "id": "us",
            "name": "US quality",
            "equity": 91800.0,
            "total_return": -0.082,
            "last_day": "2026-12-18",
            "currency": "USD",
            "initial_cash": 100000.0,
            "status": "ready",
        }],
    }))
    us_auto = tmp_path / "us-auto"
    us_auto.mkdir()
    (us_auto / "report.json").write_text(json.dumps({
        "equity": 1_042_900.0,
        "day": "2026-12-18",
        "stamp": "2026-12-18T21:00:00",
    }))
    (us_auto / "status.json").write_text(json.dumps({"stamp": "2026-12-18T21:00:00", "error": None}))
    lab = tmp_path / "strategy-lab"
    lab.mkdir()
    (lab / "strategy-paper.json").write_text(json.dumps({
        "updated": "2026-12-21T00:00:00+00:00",
        "warnings": [],
        "books": [{
            "id": "equity-v1-momentum",
            "title": "跳月动量",
            "created": "2026-12-20",
            "asof": "2026-12-20",
            "capital": 100000.0,
            "cash": 100000.0,
            "equity": 100000.0,
            "status": "watching",
        }],
    }))
    store = NewsPolicyStore(tmp_path / "news.sqlite3")
    store.add_manual(
        title="央行议息窗口",
        summary="仅作背景",
        category="macro",
        market="US",
        symbols=[],
        tags=["FOMC"],
        source="desk",
        url="",
        published_at=datetime.now(timezone.utc).isoformat(),
    )
    payload = build_runtime_status(root=tmp_path)
    history_row = next(row for row in payload["strategies"] if row["id"] == "history:us")
    assert history_row["return"]["kind"] == "history_replay"
    assert history_row["return"]["total_return"] == -0.082
    us_row = next(row for row in payload["strategies"] if row["id"] == "us-auto")
    assert us_row["return"]["kind"] == "forward_paper"
    assert us_row["return"]["equity"] == 1_042_900.0
    assert us_row["return"]["total_return"] == pytest.approx(0.0429)
    watch = next(row for row in payload["strategies"] if row["id"] == "equity-v1-momentum")
    assert watch["return"]["equity"] == 100000.0
    assert "历史复核" in watch["return"]["note"]
    assert payload["news"]["empty"] is False
    assert payload["news"]["items"][0]["title"] == "央行议息窗口"
    assert payload["news"]["items"][0]["category"] == "macro"


def test_runtime_api_is_read_only(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTIT_HOME", str(tmp_path))
    monkeypatch.setenv("QUANTIT_NEWS_POLICY_DB", str(tmp_path / "news.sqlite3"))
    app = FastAPI()
    attach_runtime_routes(app)
    client = TestClient(app)
    response = client.get("/api/v1/runtime-status")
    assert response.status_code == 200
    body = response.json()
    assert body["timezone"] == "Asia/Shanghai"
    assert len(body["reminders"]) == 8
    noon = next(job for job in body["reminders"] if job["id"] == "special-events")
    assert noon["name"] == "特殊与重大事件汇报"
    assert noon["times"] == ["每日 12:00"]
    assert noon["writes_accounts"] is False
    assert noon["read_only"] is True
    assert body["news"]["empty"] is True
    assert Path(tmp_path / "news.sqlite3").exists() is False
    assert client.post("/api/v1/runtime-status").status_code == 405
