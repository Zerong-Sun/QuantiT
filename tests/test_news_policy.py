"""News & policy store, classification, refresh isolation, and API."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from quantit.data.provider import DataProvider
from quantit.markets.cn import CNAdapter
from quantit.markets.hk import HKAdapter
from quantit.markets.registry import MarketRegistry
from quantit.markets.us import USAdapter
from quantit.news_policy.classify import classify_item
from quantit.news_policy.service import refresh_news_policy
from quantit.news_policy.sources import NEWS_POLICY_SOURCES, parse_feed
from quantit.news_policy.store import NewsPolicyStore, default_db_path
from quantit.paper.broker import PaperBroker
from quantit.paper.db import create_session

NOW = datetime(2026, 12, 26, 8, 0, tzinfo=timezone.utc)

RSS_FED = b"""<?xml version="1.0"?>
<rss version="2.0"><channel>
<item>
  <title>Federal Reserve issues FOMC statement on interest rates</title>
  <link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20261225a.htm</link>
  <description>The Committee decided to maintain the target range.</description>
  <pubDate>Thu, 25 Dec 2026 19:00:00 GMT</pubDate>
</item>
<item>
  <title>Minutes of the Federal Reserve Board</title>
  <link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20261224a.htm</link>
  <description>Policy discussion.</description>
  <pubDate>Wed, 24 Dec 2026 19:00:00 GMT</pubDate>
</item>
</channel></rss>
"""

RSS_CN = b"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel>
<item>
  <title>\xe8\xaf\x81\xe7\x9b\x91\xe4\xbc\x9a\xe5\x8f\x91\xe5\xb8\x83\xe5\x86\x8d\xe8\x9e\x8d\xe8\xb5\x84\xe6\x96\xb0\xe8\xa7\x84</title>
  <link>https://www.chinanews.com.cn/cj/2026/12-25/policy.shtml</link>
  <description>A\xe8\x82\xa1\xe6\x94\xbf\xe7\xad\x96</description>
  <pubDate>Thu, 25 Dec 2026 02:00:00 GMT</pubDate>
</item>
</channel></rss>
"""

HKMA_JSON = b"""{"header":{"success":true},"result":{"records":[
  {"title":"HKMA reminds public of scam alerts","link":"https://www.hkma.gov.hk/eng/news/item-1","date":"2026-12-24"}
]}}
"""


def _store(tmp_path: Path) -> NewsPolicyStore:
    return NewsPolicyStore(tmp_path / "news_policy.sqlite3")


def test_default_db_path_honors_env(monkeypatch, tmp_path):
    target = tmp_path / "custom.sqlite3"
    monkeypatch.setenv("QUANTIT_NEWS_POLICY_DB", str(target))
    assert default_db_path() == target


def test_schema_and_upsert_dedup_by_canonical_url(tmp_path):
    store = _store(tmp_path)
    first = store.upsert(
        {
            "title": "Fed holds rates",
            "summary": "Unchanged.",
            "category": "policy",
            "market": "US",
            "symbols": ["SPY"],
            "tags": ["FOMC"],
            "source": "Federal Reserve",
            "url": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261225a.htm#top",
            "published_at": "2026-12-25T19:00:00+00:00",
            "origin": "feed",
        },
        fetched_at=NOW.isoformat(),
    )
    second = store.upsert(
        {
            "title": "Fed holds rates (updated)",
            "summary": "Target range unchanged.",
            "category": "policy",
            "market": "US",
            "symbols": ["SPY"],
            "tags": ["FOMC"],
            "source": "Federal Reserve",
            "url": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261225a.htm",
            "published_at": "2026-12-25T19:00:00+00:00",
            "origin": "feed",
        },
        fetched_at=(NOW + timedelta(minutes=5)).isoformat(),
    )
    assert first["inserted"] is True
    assert second["inserted"] is False
    assert second["updated"] is True
    rows = store.query(limit=10)
    assert len(rows) == 1
    assert rows[0]["title"] == "Fed holds rates (updated)"
    assert rows[0]["url"].endswith("monetary20261225a.htm")
    assert rows[0]["origin"] == "feed"


def test_dedup_without_url_uses_content_hash(tmp_path):
    store = _store(tmp_path)
    payload = {
        "title": "Manual tariff note",
        "summary": "Research reminder",
        "category": "policy",
        "market": "GLOBAL",
        "symbols": [],
        "tags": ["tariff"],
        "source": "desk",
        "url": "",
        "published_at": "2026-12-20T00:00:00+00:00",
        "origin": "manual",
    }
    a = store.upsert(payload, fetched_at=NOW.isoformat())
    b = store.upsert(payload, fetched_at=NOW.isoformat())
    assert a["inserted"] is True
    assert b["inserted"] is False
    assert len(store.query()) == 1


def test_query_filters_and_newest_first(tmp_path):
    store = _store(tmp_path)
    items = [
        dict(title="US CPI cools", summary="Inflation", category="macro", market="US",
             symbols=["SPY"], tags=["CPI"], source="BLS", url="https://example.com/cpi",
             published_at="2026-12-24T12:00:00+00:00", origin="feed"),
        dict(title="HKMA scam campaign", summary="Hong Kong", category="policy", market="HK",
             symbols=[], tags=["HKMA"], source="HKMA", url="https://example.com/hkma",
             published_at="2026-12-23T12:00:00+00:00", origin="feed"),
        dict(title="A-share refinancing rules", summary="CSRC", category="policy", market="CN",
             symbols=["600519.SS"], tags=["CSRC"], source="CSRC", url="https://example.com/cn",
             published_at="2026-12-10T12:00:00+00:00", origin="manual"),
        dict(title="Old global markets wrap", summary="archive", category="market", market="GLOBAL",
             symbols=[], tags=[], source="BBC", url="https://example.com/old",
             published_at="2026-11-01T12:00:00+00:00", origin="feed"),
    ]
    for item in items:
        store.upsert(item, fetched_at=NOW.isoformat())

    newest = store.query(limit=10)
    assert [row["title"] for row in newest] == [
        "US CPI cools",
        "HKMA scam campaign",
        "A-share refinancing rules",
        "Old global markets wrap",
    ]
    assert [row["title"] for row in store.query(market="HK")] == ["HKMA scam campaign"]
    assert [row["title"] for row in store.query(category="macro")] == ["US CPI cools"]
    assert [row["title"] for row in store.query(symbol="600519.SS")] == ["A-share refinancing rules"]
    assert [row["title"] for row in store.query(q="CPI")] == ["US CPI cools"]
    recent = store.query(days=7, now=NOW)
    assert {row["title"] for row in recent} == {"US CPI cools", "HKMA scam campaign"}
    assert len(store.query(limit=2)) == 2


def test_classify_policy_macro_and_markets():
    policy = classify_item("Federal Reserve issues FOMC statement on interest rates", "US")
    assert policy["category"] == "policy" and policy["market"] == "US"
    macro = classify_item("US CPI inflation and PCE prices", "GLOBAL")
    assert macro["category"] == "macro" and macro["market"] == "US"
    hk = classify_item("HKMA launches Hong Kong dollar operations", "HK")
    assert hk["market"] == "HK"
    cn = classify_item("证监会发布再融资新规", "CN")
    assert cn["category"] == "policy" and cn["market"] == "CN"
    company = classify_item("Apple AAPL earnings beat estimates", "US")
    assert company["category"] == "company"
    assert "AAPL" in company["symbols"]
    prose = classify_item("Tai Tong Riding Club takes in 4 horses from Hong Kong stable", "HK")
    assert prose["symbols"] == []
    assert prose["market"] == "HK"


def test_parse_rss_and_hkma_json_never_invents_items():
    fed = parse_feed(RSS_FED, NEWS_POLICY_SOURCES["fed"], now=NOW)
    assert len(fed) == 2
    assert fed[0]["url"].startswith("https://www.federalreserve.gov/")
    assert "FOMC" in fed[0]["title"]
    hkma = parse_feed(HKMA_JSON, NEWS_POLICY_SOURCES["hkma"], now=NOW)
    assert len(hkma) == 1
    assert hkma[0]["published_at"] == "2026-12-24"
    with pytest.raises(ValueError):
        parse_feed(b"<!DOCTYPE a [<!ENTITY x SYSTEM 'file:///etc/passwd'>]><rss/>", NEWS_POLICY_SOURCES["fed"], now=NOW)


def test_refresh_upserts_live_items_and_isolates_source_failures(tmp_path):
    store = _store(tmp_path)
    store.upsert(
        dict(title="Saved headline", summary="", category="market", market="US",
             symbols=[], tags=[], source="WSJ", url="https://example.com/saved",
             published_at="2026-12-22T00:00:00+00:00", origin="feed"),
        fetched_at=NOW.isoformat(),
    )

    def fetch(url: str) -> bytes:
        if "federalreserve.gov" in url:
            return RSS_FED
        if "chinanews.com.cn" in url:
            return RSS_CN
        if "hkma.gov.hk" in url:
            return HKMA_JSON
        raise TimeoutError("offline")

    result = refresh_news_policy(store, fetch=fetch, now=NOW)
    assert result["inserted"] >= 3
    titles = {row["title"] for row in store.query(limit=50)}
    assert "Saved headline" in titles
    assert any("FOMC" in title for title in titles)
    failed = [s for s in result["sources"] if s["error"]]
    ok = [s for s in result["sources"] if not s["error"]]
    assert ok and failed
    assert result["updated_at"]


def test_refresh_all_sources_fail_does_not_fabricate_items(tmp_path):
    store = _store(tmp_path)

    def fetch(_url: str) -> bytes:
        raise ConnectionError("offline")

    result = refresh_news_policy(store, fetch=fetch, now=NOW)
    assert result["inserted"] == 0
    assert result["updated"] == 0
    assert store.query() == []
    assert all(source["error"] for source in result["sources"])
    assert store.meta()["last_refresh_at"]


def test_manual_entry_and_delete_only_manual(tmp_path):
    store = _store(tmp_path)
    feed = store.upsert(
        dict(title="Feed item", summary="", category="market", market="US",
             symbols=[], tags=[], source="BBC", url="https://example.com/feed",
             published_at=NOW.isoformat(), origin="feed"),
        fetched_at=NOW.isoformat(),
    )
    manual = store.add_manual(
        title="US-China tariff watch",
        summary="Desk research note",
        category="policy",
        market="GLOBAL",
        symbols=["FXI"],
        tags=["tariff"],
        source="desk",
        url="",
        published_at=NOW.isoformat(),
        fetched_at=NOW.isoformat(),
    )
    assert manual["origin"] == "manual"
    with pytest.raises(ValueError, match="manual"):
        store.delete(feed["id"])
    store.delete(manual["id"])
    remaining = store.query()
    assert len(remaining) == 1 and remaining[0]["origin"] == "feed"


class _FakeProvider(DataProvider):
    def fetch(self, symbol, start, end, interval: str = "1d"):
        raise ValueError("unused")


def _client(tmp_path, monkeypatch) -> TestClient:
    import pandas as pd

    monkeypatch.setenv("QUANTIT_NEWS_POLICY_DB", str(tmp_path / "news_policy.sqlite3"))
    monkeypatch.setenv("QUANTIT_NEWS_POLICY", "0")
    monkeypatch.setenv("QUANTIT_OBSERVATORY", "0")
    monkeypatch.setenv("QUANTIT_RUNNER", "0")
    monkeypatch.setenv("QUANTIT_CLOSELOOP", "0")
    monkeypatch.setenv("QUANTIT_WATCHLIST", "0")

    class Provider(DataProvider):
        def fetch(self, symbol, start, end, interval: str = "1d"):
            dates = pd.date_range("2024-06-03", periods=3, freq="B")
            return pd.DataFrame(
                {"open": [1, 2, 3], "high": [2, 3, 4], "low": [0.5, 1, 2], "close": [1, 2, 3], "volume": [1, 1, 1]},
                index=dates,
            )

    registry = MarketRegistry()
    registry.register(USAdapter(provider=Provider()))
    registry.register(HKAdapter(provider=Provider()))
    registry.register(CNAdapter(provider=Provider()))
    session = create_session("sqlite:///:memory:")
    broker = PaperBroker(session, registry=registry, now=lambda: datetime(2024, 6, 10, 10, 0, 0))
    from quantit.api.app import create_app

    return TestClient(create_app(broker=broker, registry=registry))


def test_api_list_refresh_manual_and_offline(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    empty = client.get("/api/v1/news-policy")
    assert empty.status_code == 200
    body = empty.json()
    assert body["items"] == []
    assert body["total"] == 0
    assert "sources" in body

    created = client.post(
        "/api/v1/news-policy",
        json={
            "title": "Desk note on PCE",
            "summary": "Watch Friday release",
            "category": "macro",
            "market": "US",
            "symbols": ["SPY"],
            "tags": ["PCE"],
            "source": "desk",
        },
    )
    assert created.status_code == 200
    item = created.json()
    assert item["origin"] == "manual"
    listed = client.get("/api/v1/news-policy?market=US&category=macro&q=PCE&days=0").json()
    assert listed["total"] == 1
    assert listed["items"][0]["title"] == "Desk note on PCE"

    def boom(*_a, **_k):
        raise ConnectionError("offline")

    monkeypatch.setattr("quantit.news_policy.service.fetch_bytes", boom)
    refresh = client.post("/api/v1/news-policy/refresh")
    assert refresh.status_code == 200
    payload = refresh.json()
    assert payload["inserted"] == 0
    assert payload["sources"]
    assert all(src.get("error") for src in payload["sources"])
    still = client.get("/api/v1/news-policy?days=0").json()
    assert still["total"] == 1
    assert still["items"][0]["origin"] == "manual"

    deleted = client.delete(f"/api/v1/news-policy/{item['id']}")
    assert deleted.status_code == 200
    assert client.get("/api/v1/news-policy?days=0").json()["total"] == 0


def test_api_rejects_invalid_filters(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    assert client.get("/api/v1/news-policy?market=JP").status_code == 422
    assert client.get("/api/v1/news-policy?category=rumor").status_code == 422
    assert client.get("/api/v1/news-policy?days=9").status_code == 422
    bad = client.post("/api/v1/news-policy", json={"title": "", "category": "policy", "market": "US"})
    assert bad.status_code == 422


def test_manual_refresh_respects_running_worker(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    from quantit.news_policy.service import NewsPolicyWorker
    monkeypatch.setattr(NewsPolicyWorker, "refresh", lambda self: {"busy": True})
    assert client.post("/api/v1/news-policy/refresh").json() == {"busy": True}
