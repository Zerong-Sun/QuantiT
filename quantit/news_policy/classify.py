"""Keyword classification for news and policy items. Never invents headlines."""

from __future__ import annotations

import re

MARKETS = ("US", "HK", "CN", "GLOBAL")
CATEGORIES = ("policy", "macro", "market", "sector", "company")

_POLICY = re.compile(
    r"interest rate|federal reserve|\bFOMC\b|monetary policy|tariff|sanction|"
    r"regulation|policy|white house|treasury|\bSEC\b|\bCSRC\b|"
    r"利率|央行|降息|加息|货币政策|关税|制裁|证监会|监管|金管局|联储|美联储|"
    r"国务院|发改委|财政部|再融资|新规",
    re.I,
)
_MACRO = re.compile(
    r"payroll|inflation|unemployment|\bGDP\b|\bCPI\b|\bPCE\b|\bPMI\b|"
    r"非农|通胀|经济数据|就业|物价|宏观",
    re.I,
)
_SECTOR = re.compile(
    r"semiconductor|\bchip\b|energy sector|banking sector|\bsector\b|"
    r"行业|半导体|新能源|银行股|地产|光伏|医药",
    re.I,
)
_COMPANY = re.compile(
    r"earnings|shares of|\bInc\b|\bLtd\b|guidance|buyback|"
    r"公司|财报|业绩|回购|中标",
    re.I,
)
_MARKET_HINTS = (
    ("HK", re.compile(r"hong kong|hang seng|\bHKMA\b|\bHKEX\b|港股|恒生|金管局|港交所|香港", re.I)),
    ("CN", re.compile(r"\bA-?shares?\b|shanghai|shenzhen|\bCSRC\b|A股|上证|深证|证监会|中国人民银行|央行.*中国|沪深", re.I)),
    ("US", re.compile(r"federal reserve|\bFOMC\b|wall street|nasdaq|\bSEC\b|\bCPI\b|\bPCE\b|美联储|美股|美国", re.I)),
)
_SYMBOL = re.compile(
    r"(?:\$([A-Z]{1,5})\b)|(?:\b(\d{4,5}\.HK|\d{6}\.(?:SS|SZ)|[A-Z]{2,5})\b)"
)
_SYMBOL_STOP = {
    "US", "HK", "CN", "UK", "EU", "UN", "AI", "CEO", "CFO", "ETF", "IPO", "GDP",
    "CPI", "PCE", "PMI", "FED", "SEC", "FOMC", "USD", "CNY", "HKD", "THE", "AND",
    "FOR", "NEW", "ALL", "RSS", "API", "NYSE", "IMF", "YOY", "QOQ", "FROM",
    "WITH", "THIS", "THAT", "HAVE", "WILL", "OVER", "AFTER", "INTO", "THAN",
    "THEY", "THEIR", "WHAT", "WHEN", "WERE", "BEEN", "ALSO", "JUST", "MORE",
}


def classify_item(title: str, default_market: str, summary: str = "") -> dict:
    text = f"{title} {summary}".strip()
    market = default_market if default_market in MARKETS else "GLOBAL"
    for code, pattern in _MARKET_HINTS:
        if pattern.search(text):
            market = code
            break
    if _POLICY.search(text):
        category = "policy"
    elif _MACRO.search(text):
        category = "macro"
    elif _COMPANY.search(text):
        category = "company"
    elif _SECTOR.search(text):
        category = "sector"
    else:
        category = "market"
    symbols = []
    for dollar, token in _SYMBOL.findall(f"{title} {summary}"):
        value = (dollar or token).upper()
        if not value or value in _SYMBOL_STOP or value in symbols:
            continue
        symbols.append(value)
    tags = []
    if category == "policy":
        tags.append("政策")
    elif category == "macro":
        tags.append("宏观")
    if re.search(r"tariff|关税", text, re.I):
        tags.append("关税")
    if re.search(r"interest rate|利率|FOMC|federal reserve|美联储", text, re.I):
        tags.append("利率")
    return {"market": market, "category": category, "symbols": symbols[:8], "tags": tags}
