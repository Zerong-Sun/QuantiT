"""Fetch instrument company profile from real public sources.

Never invent summary / business / hotspot text. Missing fields stay empty and are
listed under unavailable with an honest reason.
"""

from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import pandas as pd

CACHE_DIR = Path.home() / ".quantit" / "cache" / "instrument_profiles"
CACHE_TTL_SEC = 6 * 3600


def _cache_path(market: str, symbol: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", f"{market}_{symbol}")
    return CACHE_DIR / f"{safe}.json"


def _read_cache(market: str, symbol: str) -> dict[str, Any] | None:
    path = _cache_path(market, symbol)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if time.time() - float(payload.get("_cached_at", 0)) > CACHE_TTL_SEC:
        return None
    return payload.get("data")


def _write_cache(market: str, symbol: str, data: dict[str, Any]) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = _cache_path(market, symbol)
    path.write_text(
        json.dumps({"_cached_at": time.time(), "data": data}, ensure_ascii=False),
        encoding="utf-8",
    )


def _blank(market: str, symbol: str, name: str, asset_class: str) -> dict[str, Any]:
    return {
        "market": market,
        "symbol": symbol,
        "name": name,
        "asset_class": asset_class,
        "industry": None,
        "summary": None,
        "summary_source": None,
        "main_business": None,
        "main_business_source": None,
        "main_business_segments": [],
        "hotspots": [],
        "hotspot_concepts": [],
        "hotspots_source": None,
        "unavailable": [],
        "notes": [],
    }


def _cn_code(symbol: str) -> str:
    return symbol.split(".")[0].strip()


def _cn_em_flag(symbol: str) -> str:
    code = _cn_code(symbol)
    upper = symbol.upper()
    if upper.endswith(".SZ") or code.startswith(("0", "3")):
        return f"SZ{code}"
    return f"SH{code}"


def _hk_em_code(symbol: str) -> str:
    raw = symbol.upper().replace(".HK", "").strip()
    digits = re.sub(r"\D", "", raw)
    return digits.zfill(5)


def _http_json(url: str, timeout: float = 20.0) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 QuantiTPaperTerminal/0.1",
            "Referer": "https://emweb.securities.eastmoney.com/",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "ignore"))


def _add_unavailable(out: dict[str, Any], field: str, reason: str) -> None:
    out["unavailable"].append({"field": field, "reason": reason})


def _fetch_cn(out: dict[str, Any]) -> None:
    import akshare as ak

    code = _cn_code(out["symbol"])
    # Company profile / main business from cninfo
    try:
        df = ak.stock_profile_cninfo(symbol=code)
        if df is None or df.empty:
            raise ValueError("empty")
        row = df.iloc[0]
        summary = str(row.get("机构简介") or "").strip() or None
        main_biz = str(row.get("主营业务") or "").strip() or None
        industry = str(row.get("所属行业") or "").strip() or None
        name = str(row.get("A股简称") or row.get("公司名称") or "").strip()
        if name:
            out["name"] = name
        if industry:
            out["industry"] = industry
        if summary:
            out["summary"] = summary
            out["summary_source"] = "巨潮资讯 cninfo（akshare.stock_profile_cninfo）"
        else:
            _add_unavailable(out, "summary", "巨潮资讯未返回机构简介")
        if main_biz:
            out["main_business"] = main_biz
            out["main_business_source"] = "巨潮资讯 cninfo（akshare.stock_profile_cninfo）"
        else:
            _add_unavailable(out, "main_business", "巨潮资讯未返回主营业务")
    except Exception as exc:
        _add_unavailable(out, "summary", f"巨潮资讯拉取失败：{type(exc).__name__}")
        _add_unavailable(out, "main_business", f"巨潮资讯拉取失败：{type(exc).__name__}")

    # Revenue segments
    try:
        prefix = "SH" if out["symbol"].upper().endswith(".SS") or code.startswith("6") else "SZ"
        df = ak.stock_zygc_em(symbol=f"{prefix}{code}")
        if df is not None and not df.empty:
            latest = str(df.iloc[0].get("报告日期") or "")
            part = df[(df["报告日期"].astype(str) == latest) & (df["分类类型"].astype(str) == "按产品分类")]
            segs = []
            for _, r in part.head(8).iterrows():
                name = str(r.get("主营构成") or "").strip()
                if not name:
                    continue
                ratio = r.get("收入比例")
                try:
                    ratio_f = float(ratio) if pd.notna(ratio) else None
                except Exception:
                    ratio_f = None
                segs.append({"name": name, "revenue_ratio": ratio_f, "period": latest})
            out["main_business_segments"] = segs
            if segs and not out.get("main_business_source"):
                out["main_business_source"] = "东方财富主营构成（akshare.stock_zygc_em）"
            if segs and not out.get("main_business"):
                bits = []
                for s in segs[:5]:
                    if s["revenue_ratio"] is None:
                        bits.append(s["name"])
                    else:
                        bits.append(f"{s['name']} {s['revenue_ratio']*100:.1f}%")
                out["main_business"] = f"{latest} 按产品：" + "；".join(bits)
                out["main_business_source"] = "东方财富主营构成（akshare.stock_zygc_em）"
        else:
            _add_unavailable(out, "main_business_segments", "东方财富未返回主营构成")
    except Exception as exc:
        _add_unavailable(out, "main_business_segments", f"东方财富主营构成失败：{type(exc).__name__}")

    # Hot concepts + news
    try:
        hot = ak.stock_hot_keyword_em(symbol=_cn_em_flag(out["symbol"]))
        concepts = []
        if hot is not None and not hot.empty:
            for _, r in hot.head(8).iterrows():
                concepts.append(
                    {
                        "name": str(r.get("概念名称") or "").strip(),
                        "heat": int(r.get("热度") or 0),
                        "time": str(r.get("时间") or ""),
                    }
                )
            concepts = [c for c in concepts if c["name"]]
        out["hotspot_concepts"] = concepts
    except Exception as exc:
        _add_unavailable(out, "hotspot_concepts", f"东方财富热门概念失败：{type(exc).__name__}")

    try:
        news = ak.stock_news_em(symbol=code)
        items = []
        if news is not None and not news.empty:
            for _, r in news.head(5).iterrows():
                title = str(r.get("新闻标题") or "").strip()
                if not title:
                    continue
                items.append(
                    {
                        "title": title,
                        "time": str(r.get("发布时间") or ""),
                        "source": str(r.get("文章来源") or ""),
                        "url": str(r.get("新闻链接") or ""),
                        "snippet": str(r.get("新闻内容") or "")[:160],
                    }
                )
        out["hotspots"] = items
        if items or out.get("hotspot_concepts"):
            out["hotspots_source"] = "东方财富新闻/热门概念（akshare.stock_news_em / stock_hot_keyword_em）"
        if not items and not out.get("hotspot_concepts"):
            _add_unavailable(out, "hotspots", "东方财富未返回近期新闻或概念")
    except Exception as exc:
        _add_unavailable(out, "hotspots", f"东方财富新闻失败：{type(exc).__name__}")


def _fetch_hk(out: dict[str, Any]) -> None:
    import akshare as ak

    code = _hk_em_code(out["symbol"])
    try:
        df = ak.stock_hk_company_profile_em(symbol=code)
        if df is None or df.empty:
            raise ValueError("empty")
        row = df.iloc[0]
        name = str(row.get("公司名称") or "").strip()
        if name:
            out["name"] = name
        industry = str(row.get("所属行业") or "").strip() or None
        if industry:
            out["industry"] = industry
        summary = str(row.get("公司介绍") or "").strip() or None
        if summary:
            out["summary"] = summary
            out["summary_source"] = "东方财富港股公司资料（akshare.stock_hk_company_profile_em）"
        else:
            _add_unavailable(out, "summary", "东方财富未返回港股公司介绍")
        # HK profile has no separate main-business field; reuse intro excerpt note.
        if summary and not out.get("main_business"):
            out["main_business"] = None
            _add_unavailable(out, "main_business", "港股资料源无独立主营业务字段，仅有公司介绍")
        else:
            _add_unavailable(out, "main_business", "港股资料源无独立主营业务字段")
    except Exception as exc:
        _add_unavailable(out, "summary", f"港股公司资料失败：{type(exc).__name__}")
        _add_unavailable(out, "main_business", f"港股公司资料失败：{type(exc).__name__}")

    try:
        news = ak.stock_news_em(symbol=code)
        items = []
        if news is not None and not news.empty:
            for _, r in news.head(5).iterrows():
                title = str(r.get("新闻标题") or "").strip()
                if not title:
                    continue
                items.append(
                    {
                        "title": title,
                        "time": str(r.get("发布时间") or ""),
                        "source": str(r.get("文章来源") or ""),
                        "url": str(r.get("新闻链接") or ""),
                        "snippet": str(r.get("新闻内容") or "")[:160],
                    }
                )
        out["hotspots"] = items
        if items:
            out["hotspots_source"] = "东方财富新闻（akshare.stock_news_em）"
        else:
            _add_unavailable(out, "hotspots", "东方财富未返回该港股近期新闻")
    except Exception as exc:
        _add_unavailable(out, "hotspots", f"港股新闻失败：{type(exc).__name__}")


def _us_secucodes(symbol: str) -> list[str]:
    sym = symbol.upper().strip()
    # Common Yahoo/EM suffixes: O=NASDAQ, N=NYSE, A=AMEX, P=NYSE Arca (ETFs)
    return [f"{sym}.O", f"{sym}.N", f"{sym}.P", f"{sym}.A", sym]


def _fetch_us_eastmoney_profile(symbol: str) -> dict[str, Any] | None:
    for code in _us_secucodes(symbol):
        filt = f'(SECUCODE="{code}")' if "." in code else f'(SECURITY_CODE="{code}")'
        q = urllib.parse.urlencode(
            {
                "reportName": "RPT_USF10_INFO_ORGPROFILE",
                "columns": "ALL",
                "filter": filt,
                "pageNumber": "1",
                "pageSize": "1",
            }
        )
        url = "https://datacenter.eastmoney.com/securities/api/data/v1/get?" + q
        try:
            data = _http_json(url)
        except Exception:
            continue
        rows = ((data.get("result") or {}).get("data")) or []
        if rows:
            return rows[0]
    return None


def _fetch_us(out: dict[str, Any]) -> None:
    import akshare as ak

    row = _fetch_us_eastmoney_profile(out["symbol"])
    if row:
        name = str(row.get("ORG_NAME") or row.get("SECURITY_NAME_ABBR") or "").strip()
        if name:
            out["name"] = name
        industry = str(row.get("BELONG_INDUSTRY") or "").strip() or None
        if industry:
            out["industry"] = industry
        summary = str(row.get("ORG_PROFILE") or "").strip() or None
        if summary:
            out["summary"] = summary
            out["summary_source"] = "东方财富美股 F10 机构简介（RPT_USF10_INFO_ORGPROFILE）"
        else:
            _add_unavailable(out, "summary", "东方财富美股 F10 未返回机构简介")
        # No dedicated main-business field in this report.
        _add_unavailable(out, "main_business", "美股 F10 机构简介接口无独立主营业务字段")
    else:
        if out.get("asset_class") == "etf":
            _add_unavailable(out, "summary", "ETF/基金暂无稳定的公司简介数据源")
            _add_unavailable(out, "main_business", "ETF/基金暂无主营业务字段")
            out["notes"].append("指数/ETF 通常没有公司简介；名称来自本地行情元数据。")
        else:
            _add_unavailable(out, "summary", "东方财富美股 F10 未找到该代码")
            _add_unavailable(out, "main_business", "东方财富美股 F10 未找到该代码")

    try:
        news = ak.stock_news_em(symbol=out["symbol"].upper())
        items = []
        if news is not None and not news.empty:
            for _, r in news.head(5).iterrows():
                title = str(r.get("新闻标题") or "").strip()
                if not title:
                    continue
                items.append(
                    {
                        "title": title,
                        "time": str(r.get("发布时间") or ""),
                        "source": str(r.get("文章来源") or ""),
                        "url": str(r.get("新闻链接") or ""),
                        "snippet": str(r.get("新闻内容") or "")[:160],
                    }
                )
        out["hotspots"] = items
        if items:
            out["hotspots_source"] = "东方财富新闻（akshare.stock_news_em）"
        else:
            _add_unavailable(out, "hotspots", "东方财富未返回该美股/ETF 近期新闻")
    except Exception as exc:
        _add_unavailable(out, "hotspots", f"美股新闻失败：{type(exc).__name__}")


def fetch_instrument_profile(
    market: str,
    symbol: str,
    *,
    name: str = "",
    asset_class: str = "equity",
    use_cache: bool = True,
) -> dict[str, Any]:
    market = (market or "").strip().lower()
    symbol = (symbol or "").strip()
    if use_cache:
        cached = _read_cache(market, symbol)
        if cached is not None:
            cached = dict(cached)
            cached["cached"] = True
            return cached

    out = _blank(market, symbol, name or symbol, asset_class)
    if market == "cn":
        if asset_class in {"index"}:
            out["notes"].append("指数一般没有公司简介；下方仅展示可得说明。")
            _add_unavailable(out, "summary", "指数无公司简介")
            _add_unavailable(out, "main_business", "指数无主营业务")
            # still try news by bare code when possible
            try:
                import akshare as ak

                code = _cn_code(symbol)
                news = ak.stock_news_em(symbol=code)
                items = []
                if news is not None and not news.empty:
                    for _, r in news.head(5).iterrows():
                        title = str(r.get("新闻标题") or "").strip()
                        if title:
                            items.append(
                                {
                                    "title": title,
                                    "time": str(r.get("发布时间") or ""),
                                    "source": str(r.get("文章来源") or ""),
                                    "url": str(r.get("新闻链接") or ""),
                                    "snippet": str(r.get("新闻内容") or "")[:160],
                                }
                            )
                out["hotspots"] = items
                if items:
                    out["hotspots_source"] = "东方财富新闻（akshare.stock_news_em）"
            except Exception as exc:
                _add_unavailable(out, "hotspots", f"指数新闻失败：{type(exc).__name__}")
        else:
            _fetch_cn(out)
    elif market == "hk":
        if asset_class == "etf":
            out["notes"].append("ETF 可能没有完整公司简介。")
        _fetch_hk(out)
    elif market == "us":
        _fetch_us(out)
    else:
        _add_unavailable(out, "summary", f"市场 {market} 尚未接入公司资料源")
        _add_unavailable(out, "main_business", f"市场 {market} 尚未接入公司资料源")
        _add_unavailable(out, "hotspots", f"市场 {market} 尚未接入热点源")

    out["cached"] = False
    _write_cache(market, symbol, out)
    return out
