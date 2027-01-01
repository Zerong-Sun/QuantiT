"""Optional AKShare observation for CN/HK statements. Never a core dependency."""

from __future__ import annotations


def akshare_available() -> bool:
    try:
        import akshare  # noqa: F401
        return True
    except Exception:
        return False


def observe_cn_hk(market: str, symbol: str) -> dict:
    market = market.upper()
    symbol = symbol.strip()
    if market not in {"CN", "HK"}:
        return {"ok": False, "error": "观察接口只接受 CN 或 HK。", "rows": []}
    if not akshare_available():
        return {
            "ok": False,
            "error": "未安装 AKShare，A 股/港股观察不可用。未补造报表。",
            "rows": [],
            "market": market,
            "symbol": symbol,
        }
    import akshare as ak

    try:
        if market == "CN":
            frame = ak.stock_financial_abstract(symbol=symbol)
        else:
            code = symbol.replace(".HK", "").zfill(5)
            frame = ak.stock_financial_hk_analysis_indicator_em(symbol=code)
    except Exception as exc:
        return {
            "ok": False,
            "error": f"AKShare 拉取失败：{exc}",
            "rows": [],
            "market": market,
            "symbol": symbol,
        }
    rows = []
    if frame is not None and hasattr(frame, "head"):
        preview = frame.head(12)
        rows = preview.astype(str).to_dict(orient="records")
    return {
        "ok": True,
        "market": market,
        "symbol": symbol,
        "source": "akshare",
        "note": "仅作观察，不进入美股 DCF，不改策略参数。",
        "rows": rows,
    }
