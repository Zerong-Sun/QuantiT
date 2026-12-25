"""Public no-key news and policy feeds covering US, HK, CN and global markets."""

from __future__ import annotations

from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
import html
import json
import re
from urllib.parse import urlsplit, urlunsplit
import xml.etree.ElementTree as ET

import requests

from quantit.news_policy.classify import classify_item

NEWS_POLICY_SOURCES = {
    "fed": {
        "name": "美联储公告",
        "url": "https://www.federalreserve.gov/feeds/press_all.xml",
        "market": "US",
        "format": "rss",
    },
    "fed_monetary": {
        "name": "美联储货币政策",
        "url": "https://www.federalreserve.gov/feeds/press_monetary.xml",
        "market": "US",
        "format": "rss",
    },
    "sec": {
        "name": "美国证监会新闻稿",
        "url": "https://www.sec.gov/news/pressreleases.rss",
        "market": "US",
        "format": "rss",
    },
    "wsj_markets": {
        "name": "WSJ Markets",
        "url": "https://feeds.a.dj.com/rss/RSSMarketsMain.xml",
        "market": "US",
        "format": "rss",
    },
    "bbc_business": {
        "name": "BBC 商业新闻",
        "url": "https://feeds.bbci.co.uk/news/business/rss.xml",
        "market": "GLOBAL",
        "format": "rss",
    },
    "china_finance": {
        "name": "中新网财经",
        "url": "https://www.chinanews.com.cn/rss/finance.xml",
        "market": "CN",
        "format": "rss",
    },
    "hkma": {
        "name": "香港金管局新闻稿",
        "url": "https://api.hkma.gov.hk/public/press-releases?lang=en&pagesize=100",
        "market": "HK",
        "format": "hkma_json",
    },
    "hkex": {
        "name": "港交所新闻稿",
        "url": "https://www.hkex.com.hk/Services/RSS-Feeds/News-Releases?sc_lang=en",
        "market": "HK",
        "format": "rss",
    },
    "hkgov": {
        "name": "香港特区政府新闻公报",
        "url": "https://www.info.gov.hk/gia/rss/general_zh.xml",
        "market": "HK",
        "format": "rss",
    },
    "scmp": {
        "name": "南华早报",
        "url": "https://www.scmp.com/rss/2/feed",
        "market": "HK",
        "format": "rss",
    },
}

USER_AGENT = "QuantiT/0.1 (local research workbench; +https://github.com/Zerong-Sun/QuantiT)"
MAX_BYTES = 8_000_000


def fetch_bytes(url: str, timeout: tuple[float, float] = (8, 20)) -> bytes:
    response = requests.get(url, timeout=timeout, headers={"User-Agent": USER_AGENT})
    response.raise_for_status()
    if len(response.content) > MAX_BYTES:
        raise ValueError("Source response exceeds 8 MB")
    return response.content


def safe_url(raw: str) -> str | None:
    try:
        parts = urlsplit((raw or "").strip())
    except ValueError:
        return None
    if parts.scheme not in {"http", "https"} or not parts.netloc or parts.username or parts.password:
        return None
    return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))


def _clean_text(raw: str | None) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", "", raw or ""))
    return re.sub(r"\s+", " ", text).strip()


def _parse_published(raw: str | None, source: dict, now: datetime) -> tuple[str | None, bool]:
    """Return (published_at, skip). Future timestamps are skipped, not rewritten."""
    if not raw:
        return None, False
    try:
        if source.get("format") == "hkma_json":
            value = date.fromisoformat(str(raw)[:10])
            if value > now.date():
                return None, True
            return value.isoformat(), False
        value = parsedate_to_datetime(raw)
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        value = value.astimezone(timezone.utc)
        if value > now:
            return None, True
        return value.isoformat(), False
    except (TypeError, ValueError, OverflowError):
        return None, False


def parse_feed(payload: bytes, source: dict, now: datetime | None = None) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    rows: list[tuple[str | None, str | None, str | None, str | None]] = []
    if source.get("format") == "hkma_json":
        data = json.loads(payload)
        if data.get("header", {}).get("success") is not True:
            raise ValueError("HKMA API did not succeed")
        records = data.get("result", {}).get("records")
        if not isinstance(records, list) or not records:
            raise ValueError("HKMA API returned no records")
        for record in records:
            if isinstance(record, dict):
                rows.append((record.get("title"), record.get("link"), record.get("date"), record.get("content")))
    else:
        upper = payload.upper()
        if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
            raise ValueError("DTD/entity declarations are not accepted in feeds")
        root = ET.fromstring(payload)
        for item in root.findall(".//item"):
            link = item.findtext("link") or item.findtext("guid")
            rows.append((item.findtext("title"), link, item.findtext("pubDate"), item.findtext("description")))
    result = []
    for raw_title, raw_url, raw_date, raw_summary in rows:
        title = _clean_text(raw_title)[:400]
        url = safe_url(raw_url or "")
        if not title or not url:
            continue
        published, skip = _parse_published(raw_date, source, now)
        if skip:
            continue
        summary = _clean_text(raw_summary)[:800]
        classified = classify_item(title, source.get("market") or "GLOBAL", summary)
        result.append(
            {
                "title": title,
                "summary": summary,
                "url": url,
                "source": source["name"],
                "published_at": published,
                "market": classified["market"],
                "category": classified["category"],
                "symbols": classified["symbols"],
                "tags": classified["tags"],
                "origin": "feed",
            }
        )
    if not result:
        raise ValueError("Feed contains no usable articles")
    return result
