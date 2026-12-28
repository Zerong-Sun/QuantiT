"""Sync the T+1 archive and build the read-only workbench payload.

A failed fetch records the error and keeps the previous classification.
It does not create a flow, a behavior or an event.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
import threading
from zoneinfo import ZoneInfo

import pandas as pd

from quantit.cn_etf_flow.catalog import (
    ATTRIBUTION,
    BEHAVIOR_NORMAL,
    CORE_ETFS,
    EMPTY_REASON,
    MANAGERS,
    READ_ONLY_NOTE,
    SOURCE_NOTE,
    THRESHOLDS,
)
from quantit.cn_etf_flow.classify import build_panel
from quantit.cn_etf_flow.sources import FlowSourceError, akshare_installed, fetch_bundle
from quantit.cn_etf_flow.store import CnEtfFlowStore, utcnow

_SYNC = threading.Lock()


def default_window(today: date | None = None) -> tuple[str, str]:
    end = today or datetime.now(ZoneInfo("Asia/Shanghai")).date()
    start = end - timedelta(days=400)
    return start.isoformat(), end.isoformat()


def cooldown_label(day: dict) -> str:
    if day["behavior_code"] == BEHAVIOR_NORMAL:
        return "无独立事件"
    if day.get("event_kept"):
        return "记为新的独立事件"
    return "处于 5 个交易日冷却期，不重复计为独立事件"


def summary_line(day: dict) -> str:
    hs = day.get("hs300_ret1")
    hs_text = "沪深300 缺收盘" if hs is None else f"沪深300 {hs:+.2f}%"
    return (
        f"{day['trade_date']} 盘后确认：【{day['behavior']}】，"
        f"核心宽基合计净申赎 {day['total_flow_yi']:+.2f} 亿元"
        f"（60 日 Z={day['flow_zscore']:+.2f}），"
        f"申购同步 {int(day['buy_mgr_cnt'])}/{len(MANAGERS)} 家、{int(day['buy_etf_cnt'])}/{len(CORE_ETFS)} 只，"
        f"赎回同步 {int(day['sell_mgr_cnt'])}/{len(MANAGERS)} 家、{int(day['sell_etf_cnt'])}/{len(CORE_ETFS)} 只，"
        f"{hs_text}。"
    )


def _roster(flows: list[dict] | None) -> list[dict]:
    by_code = {row["code"]: row for row in flows or []}
    roster = []
    for item in CORE_ETFS:
        got = by_code.get(item["code"])
        if got is None:
            roster.append({
                "code": item["code"],
                "name": item["name"],
                "manager": item["manager"],
                "index_group": item["index_group"],
                "flow_yi": None,
                "sync_flag": False,
                "sync_side": "none",
                "missing": True,
            })
            continue
        roster.append({
            "code": got["code"],
            "name": got["name"],
            "manager": got["manager"],
            "index_group": got["index_group"],
            "flow_yi": round(float(got["flow_yi"]), 4),
            "sync_flag": bool(got["sync_flag"]),
            "sync_side": got["sync_side"],
            "missing": False,
        })
    return roster


def _public_day(day: dict) -> dict:
    payload = dict(day)
    for key in ("total_flow_yi", "flow_zscore", "max_buy_yi", "max_sell_yi", "core_amount_yi"):
        if payload.get(key) is not None:
            payload[key] = round(float(payload[key]), 4)
    payload["summary"] = summary_line(day)
    payload["cooldown_label"] = cooldown_label(day)
    return payload


def snapshot(store: CnEtfFlowStore, *, event_limit: int = 60) -> dict:
    meta = store.meta()
    latest = store.latest_day()
    installed = akshare_installed()
    base = {
        "synced": latest is not None,
        "flows_known": latest is not None,
        "empty_reason": None if latest is not None else EMPTY_REASON,
        "latest": _public_day(latest) if latest else None,
        "etfs": _roster(store.flows_for(latest["trade_date"]) if latest else None),
        "events": [_public_day(row) for row in store.events(event_limit)],
        "adjustments": store.adjustments(),
        "last_sync_at": meta.get("last_sync_at") or None,
        "last_status": meta.get("last_status") or None,
        "last_error": meta.get("last_error") or None,
        "akshare_installed": installed,
        "thresholds": {
            "zscore_window": THRESHOLDS.zscore_window,
            "buy_min_flow_yi": THRESHOLDS.buy_min_flow_yi,
            "buy_min_zscore": THRESHOLDS.buy_min_zscore,
            "buy_super_flow_yi": THRESHOLDS.buy_super_flow_yi,
            "buy_super_zscore": THRESHOLDS.buy_super_zscore,
            "sell_max_flow_yi": THRESHOLDS.sell_max_flow_yi,
            "sell_max_zscore": THRESHOLDS.sell_max_zscore,
            "min_sync_managers": THRESHOLDS.min_sync_managers,
            "min_sync_etfs": THRESHOLDS.min_sync_etfs,
            "manager_count": len(MANAGERS),
            "etf_count": len(CORE_ETFS),
            "single_etf_sync_yi": THRESHOLDS.single_etf_sync_yi,
            "cooldown_days": THRESHOLDS.cooldown_days,
        },
        "note": READ_ONLY_NOTE,
        "source_note": SOURCE_NOTE,
        "attribution": ATTRIBUTION,
    }
    if not installed and latest is None:
        base["last_error"] = base["last_error"] or "未安装 akshare，同步会保持空库。"
    return base


def _stamp(moment) -> str:
    return moment.isoformat()


def sync_flow(store: CnEtfFlowStore, *, frames=None, start: str | None = None,
              end: str | None = None, now=None, fetch=None) -> dict:
    """Refresh the sidecar archive. `frames` is the offline fixture path."""
    if not _SYNC.acquire(blocking=False):
        payload = snapshot(store)
        payload["busy"] = True
        payload["status"] = "busy"
        return payload
    started = now or utcnow()
    try:
        if frames is None:
            window_start, window_end = start or default_window()[0], end or default_window()[1]
            if start and not end:
                window_end = default_window()[1]
            if end and not start:
                window_start = default_window(date.fromisoformat(end))[0]
            try:
                loader = fetch or fetch_bundle
                frames = loader(window_start, window_end, store)
            except FlowSourceError as exc:
                finished = utcnow()
                store.record_run(
                    started_at=_stamp(started), finished_at=_stamp(finished),
                    status="unavailable", error=str(exc),
                )
                payload = snapshot(store)
                payload.update(status="unavailable", error=str(exc), busy=False)
                return payload
        shares, prices, index_bars = frames
        days, flows, adjustments = build_panel(shares, prices, index_bars)
        finished = utcnow()
        if not days:
            message = "没有可对齐的收盘份额与行情。不补造资金流。"
            store.record_run(
                started_at=_stamp(started), finished_at=_stamp(finished),
                status="unavailable", error=message,
            )
            payload = snapshot(store)
            payload.update(status="unavailable", error=message, busy=False)
            return payload
        note = f"剔除疑似份额拆分 {len(adjustments)} 条" if adjustments else ""
        store.save_success(
            started_at=_stamp(started), finished_at=_stamp(finished),
            days=days, flows=flows, shares=shares if isinstance(shares, pd.DataFrame) else pd.DataFrame(shares),
            adjustments=adjustments, note=note,
        )
        payload = snapshot(store)
        payload.update(status="ok", error=None, busy=False, trade_date=days[-1]["trade_date"])
        return payload
    finally:
        _SYNC.release()
