"""Deterministic SEC filing parsers. Offline, no network."""

from __future__ import annotations

from datetime import date, datetime, timezone
import html
import re
from urllib.parse import urlsplit

CATEGORIES = ("odd_lot", "merger_arb", "forced_selling")
STATUSES = ("candidate", "watching", "expired", "rejected")
FORMS_ODD_LOT = {"SC TO-I", "SC TO-T", "SC TO-I/A", "SC TO-T/A"}
FORMS_MERGER = {"DEFM14A", "SC 13E3", "SC 13E3/A", "DEFM14A/A"}
FORMS_SPIN = {"10-12B", "10-12B/A"}
FORMS_8K = {"8-K", "8-K/A"}

MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}

_TAG = re.compile(r"(?is)<(script|style).*?>.*?</\1>|<[^>]+>")
_SPACE = re.compile(r"\s+")
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_MDY = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|November|December|"
    r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.?\s+(\d{1,2}),\s+(\d{4})\b",
    re.I,
)
_DMY = re.compile(
    r"\b(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{4})\b",
    re.I,
)
_PRICE = re.compile(
    r"\$\s*([0-9]{1,3}(?:,[0-9]{3})*(?:\.[0-9]{1,4})?|[0-9]+(?:\.[0-9]{1,4})?)",
)
_RANGE = re.compile(
    r"\$\s*([0-9]+(?:\.[0-9]{1,4})?)\s*(?:to|-|–|and)\s*\$\s*([0-9]+(?:\.[0-9]{1,4})?)",
    re.I,
)
_ODD_LOT = re.compile(
    r"odd[\s-]?lot(?:s)?(?:\s+holders?)?.{0,80}(?:priority|preference|not be subject to proration)|"
    r"(?:fewer|less) than 100(?:\s+shares)?.{0,80}(?:odd[\s-]?lot|proration|priority)|"
    r"beneficially own(?:s|ed)? fewer than 100|"
    r"99(?:\s+or\s+fewer)?\s+shares",
    re.I,
)
_ODD_LOT_NEGATION = re.compile(
    r"no odd[\s-]?lot|without (?:an )?odd[\s-]?lot|odd[\s-]?lot preference is not",
    re.I,
)
_PRORATION = re.compile(r"prorat", re.I)
_MINIMUM = re.compile(r"minimum (?:tender )?condition|minimum condition", re.I)
_MERGER = re.compile(
    r"agreement and plan of merger|definitive (?:merger )?agreement|merger agreement|"
    r"to be acquired|cash merger|privatization|going[- ]private",
    re.I,
)
_ITEM_101 = re.compile(r"item\s*1\.01", re.I)
_SPIN = re.compile(r"spin[- ]?off|spinoff|distribution of .{0,40}shares|pro rata distribution", re.I)
_INDEX = re.compile(r"index (?:removal|deletion|delete)|removed from the .{0,40}index|s&p\s*500", re.I)
_CASH_CONSIDERATION = re.compile(
    r"\$\s*([0-9]+(?:\.[0-9]{1,4})?)\s*(?:per share|in cash(?: per share)?|a share)",
    re.I,
)


def strip_markup(text: str) -> str:
    cleaned = _TAG.sub(" ", text or "")
    cleaned = html.unescape(cleaned)
    return _SPACE.sub(" ", cleaned).strip()


def is_sec_url(url: str) -> bool:
    parts = urlsplit((url or "").strip())
    host = parts.netloc.lower()
    return parts.scheme == "https" and host in {"www.sec.gov", "sec.gov"} and bool(parts.path)


def normalize_form(form: str) -> str:
    return _SPACE.sub(" ", (form or "").strip().upper().replace("FORM ", ""))


def parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _as_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def find_dates(text: str) -> list[date]:
    found: list[date] = []
    for match in _ISO_DATE.finditer(text):
        parsed = _as_date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        if parsed:
            found.append(parsed)
    for match in _MDY.finditer(text):
        parsed = _as_date(int(match.group(3)), MONTHS[match.group(1).lower().rstrip(".")], int(match.group(2)))
        if parsed:
            found.append(parsed)
    for match in _DMY.finditer(text):
        parsed = _as_date(int(match.group(3)), MONTHS[match.group(2).lower()], int(match.group(1)))
        if parsed:
            found.append(parsed)
    return found


def find_date_near(text: str, keywords: tuple[str, ...]) -> str | None:
    lowered = text.lower()
    windows: list[str] = []
    for keyword in keywords:
        start = 0
        while True:
            idx = lowered.find(keyword, start)
            if idx < 0:
                break
            windows.append(text[max(0, idx - 80): idx + 160])
            start = idx + len(keyword)
    for window in windows:
        dates = find_dates(window)
        if dates:
            return dates[0].isoformat()
    dates = find_dates(text)
    return dates[0].isoformat() if dates else None


def _to_float(raw: str) -> float:
    return float(raw.replace(",", ""))


def extract_price_range(text: str) -> tuple[float | None, float | None]:
    match = _RANGE.search(text)
    if match:
        low, high = _to_float(match.group(1)), _to_float(match.group(2))
        return (min(low, high), max(low, high))
    return None, None


def extract_offer_price(text: str) -> float | None:
    low, _high = extract_price_range(text)
    if low is not None:
        return low
    preferred = _CASH_CONSIDERATION.search(text)
    if preferred:
        return _to_float(preferred.group(1))
    for keyword in ("purchase price", "offer price", "tender price", "consideration", "per share"):
        idx = text.lower().find(keyword)
        if idx >= 0:
            window = text[max(0, idx - 40): idx + 80]
            match = _PRICE.search(window)
            if match:
                return _to_float(match.group(1))
    match = _PRICE.search(text)
    return _to_float(match.group(1)) if match else None


def extract_clause(text: str, pattern: re.Pattern[str], width: int = 220) -> str:
    match = pattern.search(text)
    if not match:
        return ""
    start = max(0, match.start() - 40)
    return text[start: match.end() + width].strip()


def classify_filing(form: str, text: str) -> str | None:
    form = normalize_form(form)
    body = strip_markup(text)
    if form in FORMS_ODD_LOT:
        return "odd_lot"
    if form in FORMS_MERGER:
        return "merger_arb"
    if form in FORMS_SPIN:
        return "forced_selling"
    if form in FORMS_8K:
        if _ITEM_101.search(body) and _MERGER.search(body):
            return "merger_arb"
        if _SPIN.search(body) or _INDEX.search(body):
            return "forced_selling"
        return None
    return None


def parse_odd_lot(text: str) -> dict:
    body = strip_markup(text)
    low, high = extract_price_range(body)
    offer = extract_offer_price(body)
    negated = bool(_ODD_LOT_NEGATION.search(body))
    clause = "" if negated else extract_clause(body, _ODD_LOT)
    expiration = find_date_near(body, ("expir", "expiration date", "offer will expire", "until 5:00"))
    return {
        "offer_or_target_price": offer,
        "offer_price_low": low,
        "offer_price_high": high,
        "deadline": expiration,
        "expected_close": expiration,
        "odd_lot_clause": clause,
        "odd_lot_priority": bool(clause) and not negated,
        "proration": bool(_PRORATION.search(body)),
        "minimum_condition": bool(_MINIMUM.search(body)),
        "falsifying_clause": clause or extract_clause(body, re.compile(r"withdraw|terminat", re.I)),
    }


def parse_merger(text: str) -> dict:
    body = strip_markup(text)
    offer = extract_offer_price(body)
    close = find_date_near(body, ("expected to close", "anticipated closing", "expected closing", "closing date", "expected to be completed"))
    clause = extract_clause(body, _MERGER) or extract_clause(body, _ITEM_101)
    downside = extract_clause(body, re.compile(r"if the merger is not completed|deal[- ]break|terminat(?:e|ion) fee|standalone", re.I))
    return {
        "offer_or_target_price": offer,
        "deadline": close,
        "expected_close": close,
        "deal_clause": clause,
        "downside_clause": downside,
        "falsifying_clause": extract_clause(body, re.compile(r"condition(?:s)? to (?:the )?closing|financing condition|regulatory approval", re.I)) or clause,
    }


def parse_forced_selling(text: str) -> dict:
    body = strip_markup(text)
    effective = find_date_near(
        body,
        ("distribution date", "effective date", "spin-off is expected", "will be distributed", "index removal", "removed from"),
    )
    spin_clause = extract_clause(body, _SPIN) or extract_clause(body, _INDEX)
    who = extract_clause(body, re.compile(r"index funds?|must sell|required to sell|track(?:ing)? the", re.I))
    return {
        "offer_or_target_price": None,
        "deadline": effective,
        "expected_close": effective,
        "distribution_clause": spin_clause,
        "who_must_sell": who,
        "falsifying_clause": spin_clause,
        "concrete_catalyst": bool(effective and (spin_clause or who)),
    }


def parse_filing(filing: dict) -> dict | None:
    form = normalize_form(str(filing.get("form") or filing.get("filing_type") or ""))
    text = str(filing.get("text") or "")
    category = classify_filing(form, text)
    if category is None:
        return None
    if category == "odd_lot":
        extracted = parse_odd_lot(text)
    elif category == "merger_arb":
        extracted = parse_merger(text)
    else:
        extracted = parse_forced_selling(text)
    ticker = str(filing.get("ticker") or "").strip().upper()
    company = str(filing.get("company") or "").strip()
    source_url = str(filing.get("source_url") or "").strip()
    filing_date = str(filing.get("filing_date") or "")[:10]
    return {
        "category": category,
        "ticker": ticker,
        "company": company,
        "filing_type": form,
        "filing_date": filing_date,
        "source_url": source_url,
        "extracted": extracted,
        "deadline": extracted.get("deadline"),
        "expected_close": extracted.get("expected_close"),
        "offer_or_target_price": extracted.get("offer_or_target_price"),
    }


def status_for(parsed: dict, scan_date: str, market_price: float | None) -> str:
    extracted = parsed["extracted"]
    category = parsed["category"]
    deadline = parse_iso_date(parsed.get("deadline") or parsed.get("expected_close"))
    scan = parse_iso_date(scan_date) or datetime.now(timezone.utc).date()
    if deadline and deadline < scan:
        return "expired"
    if category == "odd_lot" and not extracted.get("odd_lot_priority"):
        return "rejected"
    if category == "merger_arb" and not parsed.get("offer_or_target_price"):
        return "rejected"
    if category == "forced_selling" and not extracted.get("concrete_catalyst"):
        return "rejected"
    if not is_sec_url(parsed.get("source_url") or ""):
        return "rejected"
    if market_price is None and category != "forced_selling":
        return "watching"
    return "candidate"
