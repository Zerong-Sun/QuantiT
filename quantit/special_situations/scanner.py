"""SEC EDGAR scanner with optional edgartools and graceful offline degradation."""

from __future__ import annotations

from datetime import datetime
import logging
import os
import time
import xml.etree.ElementTree as ET

import requests

from quantit.special_situations.audit import EMPTY_DAY_NOTE, build_audit, select_daily_pick
from quantit.special_situations.friction import spread_metrics
from quantit.special_situations.parse import parse_filing, status_for
from quantit.special_situations.store import opportunity_id, utcnow

LOG = logging.getLogger(__name__)

SCAN_FORMS = ("SC TO-I", "SC TO-T", "DEFM14A", "SC 13E3", "10-12B", "8-K")
ATOM_URL = (
    "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type={form}"
    "&company=&dateb=&owner=include&start=0&count=40&output=atom"
)
SEC_HOSTS_NOTE = "SEC EDGAR requires a declared User-Agent with contact information."


def edgar_user_agent() -> str:
    return (
        os.environ.get("SEC_EDGAR_USER_AGENT", "").strip()
        or os.environ.get("EDGAR_IDENTITY", "").strip()
    )


def edgartools_available() -> bool:
    try:
        import edgar  # noqa: F401
        return True
    except Exception:
        return False


def _configure_edgartools() -> bool:
    identity = edgar_user_agent()
    if not identity or not edgartools_available():
        return False
    try:
        from edgar import set_identity
        set_identity(identity)
        return True
    except Exception as exc:
        LOG.warning("edgartools identity setup failed: %s", exc)
        return False


def fetch_bytes(url: str, user_agent: str, timeout: float = 20) -> bytes:
    response = requests.get(
        url,
        headers={"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"},
        timeout=timeout,
    )
    response.raise_for_status()
    return response.content


def parse_atom_entries(payload: bytes, form: str) -> list[dict]:
    root = ET.fromstring(payload)
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    entries = root.findall("atom:entry", ns) or root.findall("entry")
    filings = []
    for entry in entries:
        title = (entry.findtext("atom:title", default="", namespaces=ns) or entry.findtext("title") or "").strip()
        updated = (entry.findtext("atom:updated", default="", namespaces=ns) or entry.findtext("updated") or "")[:10]
        link_el = entry.find("atom:link", ns)
        if link_el is None:
            link_el = entry.find("link")
        href = ""
        if link_el is not None:
            href = link_el.attrib.get("href") or (link_el.text or "")
        summary = (entry.findtext("atom:summary", default="", namespaces=ns) or entry.findtext("summary") or "")
        company, ticker = _split_title(title)
        filings.append(
            {
                "form": form,
                "company": company,
                "ticker": ticker,
                "filing_date": updated,
                "source_url": href,
                "text": summary,
                "index_url": href,
            }
        )
    return filings


def _split_title(title: str) -> tuple[str, str]:
    # Typical: "SC TO-I - EXAMPLE CORP (0001234567) (Filer)"
    company = title
    if " - " in title:
        company = title.split(" - ", 1)[1]
    company = company.split("(")[0].strip()
    return company, ""


def _filing_text_url(index_url: str) -> str:
    if index_url.endswith("-index.html"):
        return index_url.replace("-index.html", ".txt")
    if index_url.endswith("-index.htm"):
        return index_url.replace("-index.htm", ".txt")
    return index_url


def fetch_recent_filings(fetch=None, user_agent: str | None = None, forms: tuple[str, ...] = SCAN_FORMS) -> tuple[list[dict], list[str]]:
    user_agent = user_agent if user_agent is not None else edgar_user_agent()
    errors: list[str] = []
    if not user_agent:
        return [], ["未设置 SEC_EDGAR_USER_AGENT，跳过联网扫描。"]
    fetch = fetch or (lambda url: fetch_bytes(url, user_agent))
    filings: list[dict] = []
    _configure_edgartools()
    for form in forms:
        url = ATOM_URL.format(form=form.replace(" ", "+"))
        try:
            payload = fetch(url)
            entries = parse_atom_entries(payload, form)
        except Exception as exc:
            errors.append(f"{form}: {exc}")
            LOG.warning("EDGAR form %s failed: %s", form, exc)
            continue
        for entry in entries:
            text_url = _filing_text_url(entry.get("index_url") or entry.get("source_url") or "")
            try:
                if text_url:
                    raw = fetch(text_url)
                    entry["text"] = raw.decode("utf-8", errors="replace")
                    if text_url.startswith("https://"):
                        entry["source_url"] = text_url if "/Archives/" in text_url else entry["source_url"]
                time.sleep(0.12)
            except Exception as exc:
                errors.append(f"{form} {entry.get('company')}: {exc}")
            filings.append(entry)
        time.sleep(0.12)
    return filings, errors


def lookup_last_close(ticker: str) -> float | None:
    if not ticker:
        return None
    try:
        import yfinance as yf
        hist = yf.Ticker(ticker).history(period="5d")
        if hist is None or hist.empty:
            return None
        close = float(hist["Close"].dropna().iloc[-1])
        return close if close > 0 else None
    except Exception as exc:
        LOG.info("Quote lookup failed for %s: %s", ticker, exc)
        return None


def build_opportunity(parsed: dict, scan_date: str, market_price: float | None) -> dict:
    metrics = spread_metrics(
        category=parsed["category"],
        market_price=market_price,
        offer_or_target_price=parsed.get("offer_or_target_price"),
    )
    status = status_for(parsed, scan_date, market_price)
    item = {
        "scan_date": scan_date,
        "category": parsed["category"],
        "ticker": parsed.get("ticker") or "",
        "company": parsed.get("company") or "",
        "filing_type": parsed.get("filing_type") or "",
        "filing_date": parsed.get("filing_date"),
        "source_url": parsed.get("source_url") or "",
        "deadline": parsed.get("deadline"),
        "expected_close": parsed.get("expected_close"),
        "market_price": market_price,
        "offer_or_target_price": parsed.get("offer_or_target_price"),
        "gross_spread_pct": metrics["gross_spread_pct"],
        "estimated_friction_usd": metrics["estimated_friction_usd"],
        "net_spread_pct": metrics["net_spread_pct"],
        "net_spread_usd": metrics["net_spread_usd"],
        "net_spread_note": metrics["net_spread_note"],
        "shares": metrics["shares"],
        "status": status,
        "is_daily_pick": False,
        "extracted": parsed.get("extracted") or {},
    }
    item["audit"] = build_audit(item)
    item["id"] = opportunity_id(scan_date, item["category"], item["source_url"], item["ticker"])
    return item


def scan_filings(
    filings: list[dict],
    *,
    scan_date: str,
    quotes: dict[str, float] | None = None,
    quote_lookup=None,
) -> list[dict]:
    quotes = quotes or {}
    quote_lookup = quote_lookup or (lambda _ticker: None)
    opportunities = []
    seen = set()
    for filing in filings:
        parsed = parse_filing(filing)
        if parsed is None:
            continue
        key = (parsed["category"], parsed.get("source_url"), parsed.get("ticker"))
        if key in seen:
            continue
        seen.add(key)
        ticker = parsed.get("ticker") or ""
        price = quotes.get(ticker)
        if price is None:
            price = quote_lookup(ticker)
        opportunities.append(build_opportunity(parsed, scan_date, price))
    pick = select_daily_pick(opportunities)
    if pick is not None:
        for item in opportunities:
            item["is_daily_pick"] = item["id"] == pick["id"]
    return opportunities


def run_scan(
    *,
    scan_date: str | None = None,
    filings: list[dict] | None = None,
    quotes: dict[str, float] | None = None,
    fetch=None,
    quote_lookup=None,
    now: datetime | None = None,
) -> dict:
    now = now or utcnow()
    scan_date = scan_date or now.date().isoformat()
    started = now.isoformat()
    errors: list[str] = []
    source = "injected"
    if filings is None:
        source = "edgar"
        filings, errors = fetch_recent_filings(fetch=fetch)
        if quote_lookup is None:
            quote_lookup = lookup_last_close
    opportunities = scan_filings(
        filings or [],
        scan_date=scan_date,
        quotes=quotes,
        quote_lookup=quote_lookup,
    )
    pick = next((row for row in opportunities if row["is_daily_pick"]), None)
    empty_reason = None if pick else EMPTY_DAY_NOTE
    status = "ok"
    if errors and not opportunities:
        status = "degraded"
    elif errors:
        status = "degraded"
    finished = utcnow().isoformat()
    notes = []
    if source == "edgar" and not edgartools_available():
        notes.append("未安装 edgartools，改用 SEC Atom 与原文下载。")
    if source == "edgar" and not edgar_user_agent():
        notes.append(SEC_HOSTS_NOTE)
    return {
        "scan_date": scan_date,
        "started_at": started,
        "finished_at": finished,
        "status": status,
        "daily_pick_id": pick["id"] if pick else None,
        "daily_pick": pick,
        "empty_reason": empty_reason,
        "filing_count": len(filings or []),
        "opportunity_count": len(opportunities),
        "opportunities": opportunities,
        "errors": errors,
        "notes": " ".join(notes),
        "error": "; ".join(errors)[:350] if errors else None,
        "source": source,
        "edgartools": edgartools_available(),
        "user_agent_configured": bool(edgar_user_agent()),
    }
