"""Read-only SEC access for latest 10-K/10-Q statements. Never fabricates filings."""

from __future__ import annotations

import json
import logging
import os

import requests

from quantit.fundamentals.notes import SEC_UA_MISSING
from quantit.fundamentals.parse import parse_companyfacts, related_filings
from quantit.special_situations.scanner import edgar_user_agent, edgartools_available

LOG = logging.getLogger(__name__)
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"


class EdgarUnavailable(RuntimeError):
    pass


def _headers(user_agent: str) -> dict:
    return {"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"}


def fetch_json(url: str, user_agent: str, timeout: float = 25) -> dict:
    response = requests.get(url, headers=_headers(user_agent), timeout=timeout)
    try:
        response.raise_for_status()
    except requests.RequestException as exc:
        raise EdgarUnavailable(f"SEC 请求失败：{exc}") from exc
    return response.json()


def resolve_cik(ticker: str, user_agent: str, mapping: dict | None = None) -> str:
    payload = mapping if mapping is not None else fetch_json(TICKERS_URL, user_agent)
    wanted = ticker.upper()
    rows = payload.values() if isinstance(payload, dict) else payload
    for row in rows:
        if str(row.get("ticker") or "").upper() == wanted:
            return str(row.get("cik_str") or row.get("cik") or "").zfill(10)
    raise EdgarUnavailable(f"SEC 公司名单中没有 {wanted}")


def _from_edgartools(ticker: str) -> dict | None:
    if not edgartools_available():
        return None
    identity = edgar_user_agent()
    if not identity:
        return None
    try:
        from edgar import Company, set_identity
        set_identity(identity)
        company = Company(ticker)
        latest = None
        for form in ("10-K", "10-Q"):
            try:
                filing = company.latest(form)
            except Exception:
                filing = None
            if filing is None:
                continue
            filed = str(getattr(filing, "filing_date", "") or getattr(filing, "filed", "") or "")
            if latest is None or filed > str(latest[1]):
                latest = (filing, filed, form)
        # Prefer companyfacts-quality annual history via the same SEC JSON after identity is set.
        return {"company": getattr(company, "name", "") or "", "latest": latest}
    except Exception as exc:
        LOG.warning("edgartools lookup failed: %s", exc)
        return None


def fetch_latest_snapshot(
    ticker: str,
    *,
    user_agent: str | None = None,
    facts: dict | None = None,
    submissions: dict | None = None,
    ticker_map: dict | None = None,
) -> dict:
    identity = (user_agent if user_agent is not None else edgar_user_agent()).strip()
    if facts is None and not identity:
        raise EdgarUnavailable(SEC_UA_MISSING)
    ticker = ticker.upper().strip()
    if facts is None:
        cik = resolve_cik(ticker, identity, mapping=ticker_map)
        facts = fetch_json(FACTS_URL.format(cik=cik), identity)
        submissions = fetch_json(SUBMISSIONS_URL.format(cik=cik), identity)
        source_note = "sec-companyfacts"
        extra = _from_edgartools(ticker)
        if extra and extra.get("company"):
            facts = dict(facts)
            facts.setdefault("entityName", extra["company"])
            source_note = "edgartools+sec-companyfacts"
    snapshot = parse_companyfacts(facts, submissions, ticker)
    if facts is not None and snapshot.get("source") == "sec-companyfacts":
        snapshot["source"] = locals().get("source_note", snapshot["source"])
    if submissions:
        snapshot["thirteenf"] = related_filings(submissions, "13F", limit=5)
        snapshot["insiders"] = related_filings(submissions, "4", limit=5)
    snapshot.setdefault("notes", []).append(
        "13F 与 Form 4 仅列出最近申报身份与 EDGAR 链接；未安装或解析失败时保持列表，不补造持仓。"
    )
    return snapshot


def load_json_file(path) -> dict:
    return json.loads(open(path, encoding="utf-8").read())
