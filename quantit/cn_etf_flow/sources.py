"""Optional exchange readers for T+1 ETF shares and closes.

Live sync needs the ``cn-etf-flow`` extra (akshare). A missing package or a failed
request raises FlowSourceError and leaves the archive unchanged. Nothing here
invents a share count or a net flow.
"""

from __future__ import annotations

from datetime import date, timedelta
import importlib
import importlib.util
import time

import pandas as pd

from quantit.cn_etf_flow.catalog import ETF_MAP, SSE_CODES, SZSE_CODES

_UA = "Mozilla/5.0 (compatible; QuantiT/cn-etf-flow; research)"


class FlowSourceError(RuntimeError):
    """The share or price source is unavailable. Callers must not fill the gap."""


def akshare_installed() -> bool:
    return importlib.util.find_spec("akshare") is not None


def import_akshare():
    try:
        return importlib.import_module("akshare")
    except ImportError as exc:
        raise FlowSourceError(
            "未安装 akshare。请安装可选依赖 pip install -e '.[cn-etf-flow]'。不补造资金流。"
        ) from exc


def normalize_date(value) -> str:
    text = str(value).strip()
    if len(text) == 8 and text.isdigit():
        return f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    return text[:10]


def date_chunks(start: str, end: str, span: int = 150) -> list[tuple[str, str]]:
    cursor = date.fromisoformat(start)
    last = date.fromisoformat(end)
    chunks = []
    while cursor <= last:
        nxt = min(cursor + timedelta(days=span), last)
        chunks.append((cursor.isoformat(), nxt.isoformat()))
        cursor = nxt + timedelta(days=1)
    return chunks


def parse_sse_rows(rows: list[dict], trade_date: str) -> list[dict]:
    """SSE TOT_VOL is in 万份. Unknown codes are ignored."""
    wanted = set(SSE_CODES)
    parsed = []
    for row in rows or []:
        code = str(row.get("SEC_CODE") or "").strip().zfill(6)
        if code not in wanted:
            continue
        try:
            shares = float(row.get("TOT_VOL") or 0) * 10000.0
        except (TypeError, ValueError):
            continue
        parsed.append({
            "date": normalize_date(row.get("STAT_DATE") or trade_date),
            "code": code,
            "shares": shares,
        })
    return parsed


def parse_szse_frame(frame: pd.DataFrame) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame(columns=["date", "code", "shares"])
    renamed = frame.rename(columns={"日期": "date", "基金代码": "code", "基金份额": "shares"})
    if not {"date", "code", "shares"}.issubset(renamed.columns):
        raise FlowSourceError("深交所份额字段不符合预期。不补造资金流。")
    out = renamed[["date", "code", "shares"]].copy()
    out["code"] = out["code"].astype(str).str.zfill(6)
    out = out[out["code"].isin(SZSE_CODES)]
    out["date"] = out["date"].map(normalize_date)
    out["shares"] = pd.to_numeric(out["shares"], errors="coerce")
    return out.dropna(subset=["date", "code", "shares"])


def parse_em_hist(frame: pd.DataFrame, code: str) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame(columns=["date", "code", "close", "amount"])
    renamed = frame.rename(columns={"日期": "date", "收盘": "close", "成交额": "amount"})
    if not {"date", "close", "amount"}.issubset(renamed.columns):
        raise FlowSourceError(f"{code} 行情缺少收盘或成交额。不补造资金流。")
    out = renamed[["date", "close", "amount"]].copy()
    out["code"] = code
    out["date"] = out["date"].map(normalize_date)
    out["close"] = pd.to_numeric(out["close"], errors="coerce")
    out["amount"] = pd.to_numeric(out["amount"], errors="coerce")
    return out.dropna(subset=["date", "close", "amount"])


def parse_index_hist(frame: pd.DataFrame) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame(columns=["date", "close"])
    renamed = frame.rename(columns={"日期": "date", "收盘": "close", "date": "date", "close": "close"})
    if not {"date", "close"}.issubset(renamed.columns):
        raise FlowSourceError("沪深300行情缺少收盘。不补造资金流。")
    out = renamed[["date", "close"]].copy()
    out["date"] = out["date"].map(normalize_date)
    out["close"] = pd.to_numeric(out["close"], errors="coerce")
    return out.dropna(subset=["date", "close"]).drop_duplicates("date", keep="last")


def fetch_sse_day(trade_date: str, get=None) -> list[dict]:
    getter = get or _http_get
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            payload = getter(trade_date)
            rows = payload.get("result") if isinstance(payload, dict) else None
            return parse_sse_rows(rows or [], trade_date)
        except FlowSourceError:
            raise
        except Exception as exc:
            last_error = exc
            time.sleep(0.2 * (attempt + 1))
    raise FlowSourceError(f"上交所份额 {trade_date} 不可用：{last_error}。不补造资金流。")


def _http_get(trade_date: str) -> dict:
    import requests

    response = requests.get(
        "http://query.sse.com.cn/commonQuery.do",
        params={
            "sqlId": "COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L",
            "STAT_DATE": trade_date,
            "isPagination": "false",
        },
        headers={"Referer": "http://www.sse.com.cn/", "User-Agent": _UA},
        timeout=(4, 15),
    )
    response.raise_for_status()
    return response.json()


def fetch_index(ak, start: str, end: str) -> pd.DataFrame:
    try:
        frame = ak.index_zh_a_hist(
            symbol="000300",
            period="daily",
            start_date=start.replace("-", ""),
            end_date=end.replace("-", ""),
        )
    except Exception as exc:
        raise FlowSourceError(f"行情源不可用：{exc}。不补造资金流。") from exc
    parsed = parse_index_hist(frame)
    if parsed.empty:
        raise FlowSourceError("沪深300日线为空，无法确定交易日。不补造资金流。")
    return parsed


def fetch_prices(ak, start: str, end: str) -> pd.DataFrame:
    frames = []
    for code in ETF_MAP:
        try:
            raw = ak.fund_etf_hist_em(
                symbol=code,
                period="daily",
                start_date=start.replace("-", ""),
                end_date=end.replace("-", ""),
                adjust="",
            )
        except Exception as exc:
            raise FlowSourceError(f"{code} 行情不可用：{exc}。不补造资金流。") from exc
        frames.append(parse_em_hist(raw, code))
    prices = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["date", "code", "close", "amount"])
    if prices.empty:
        raise FlowSourceError("ETF 收盘行情为空。不补造资金流。")
    return prices


def fetch_szse_range(ak, start: str, end: str) -> pd.DataFrame:
    frames = []
    for chunk_start, chunk_end in date_chunks(start, end):
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                raw = ak.fund_scale_daily_szse(
                    start_date=chunk_start.replace("-", ""),
                    end_date=chunk_end.replace("-", ""),
                    symbol="ETF",
                )
                frames.append(parse_szse_frame(raw))
                last_error = None
                break
            except FlowSourceError:
                raise
            except Exception as exc:
                last_error = exc
                time.sleep(0.3 * (attempt + 1))
        if last_error is not None:
            raise FlowSourceError(
                f"深交所份额 {chunk_start} 至 {chunk_end} 不可用：{last_error}。不补造资金流。"
            )
    if not frames:
        return pd.DataFrame(columns=["date", "code", "shares"])
    return pd.concat(frames, ignore_index=True)


def _missing_dates(trading_dates: list[str], cached: pd.DataFrame, codes: tuple[str, ...]) -> list[str]:
    if cached.empty:
        return list(trading_dates)
    have = set(zip(cached["date"].astype(str), cached["code"].astype(str).str.zfill(6)))
    return [day for day in trading_dates if any((day, code) not in have for code in codes)]


def fetch_bundle(start: str, end: str, store=None) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Download index, ETF closes and any missing core-ETF shares. Does not write the archive."""
    ak = import_akshare()
    index = fetch_index(ak, start, end)
    prices = fetch_prices(ak, start, end)
    trading_dates = index["date"].tolist()
    cached = store.read_shares() if store is not None else pd.DataFrame(columns=["date", "code", "shares"])
    sse_missing = _missing_dates(trading_dates, cached, SSE_CODES)
    sz_missing = _missing_dates(trading_dates, cached, SZSE_CODES)
    parts: list[pd.DataFrame] = []
    if not cached.empty:
        parts.append(cached)
    if sse_missing:
        rows: list[dict] = []
        for trade_date in sse_missing:
            rows.extend(fetch_sse_day(trade_date))
        if rows:
            parts.append(pd.DataFrame(rows))
    if sz_missing:
        fetched = fetch_szse_range(ak, sz_missing[0], sz_missing[-1])
        if not fetched.empty:
            parts.append(fetched)
    if not parts:
        raise FlowSourceError("没有读到核心 ETF 份额。不补造资金流。")
    return pd.concat(parts, ignore_index=True), prices, index
