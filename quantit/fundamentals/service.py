"""Load, refresh, and export read-only fundamentals research."""

from __future__ import annotations

import json
import os
from pathlib import Path

from quantit.fundamentals.akshare_obs import observe_cn_hk
from quantit.fundamentals.audit import audit_snapshot, audit_workbook
from quantit.fundamentals.checklist import bull_bear_checklist
from quantit.fundamentals.dcf import default_assumptions, evaluate_dcf
from quantit.fundamentals.earnings import earnings_comparison
from quantit.fundamentals.edgar import EdgarUnavailable, fetch_latest_snapshot
from quantit.fundamentals.notes import ATTRIBUTION, EMPTY_NOTE, READ_ONLY_NOTE
from quantit.fundamentals.parse import normalize_snapshot
from quantit.fundamentals.store import FundamentalsStore, default_export_dir
from quantit.fundamentals.workbook import WorkbookUnavailable, build_workbook
from quantit.research.derivatives import black_scholes


def package_view(snapshot: dict | None) -> dict:
    if snapshot is None:
        return {
            "snapshot": None,
            "dcf": None,
            "earnings": None,
            "audit": None,
            "checklist": None,
            "empty_reason": EMPTY_NOTE,
            "note": READ_ONLY_NOTE,
            "attribution": ATTRIBUTION,
            "greeks_note": "期权与轮证希腊值继续使用本机 Black-Scholes 路径 quantit greeks，不调用高盛接口。",
        }
    assumptions = default_assumptions(snapshot)
    dcf = evaluate_dcf(snapshot, assumptions)
    earnings = earnings_comparison(snapshot)
    audit = audit_snapshot(snapshot)
    return {
        "snapshot": snapshot,
        "assumptions": assumptions,
        "dcf": dcf,
        "earnings": earnings,
        "audit": audit,
        "checklist": bull_bear_checklist(snapshot, dcf, audit),
        "empty_reason": None,
        "note": READ_ONLY_NOTE,
        "attribution": ATTRIBUTION,
        "greeks_note": "期权与轮证希腊值继续使用本机 Black-Scholes 路径 quantit greeks，不调用高盛接口。",
        "connections": {
            "special_situations": "/special-situations",
            "factor_lab": "/factor-lab",
            "company_profile": "交易台公司资料卡",
            "greeks_cli": "quantit greeks",
        },
    }


def load_fixture(path: str | Path) -> dict:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if "facts" in payload:
        raise ValueError("fixture looks like companyfacts; use parse_companyfacts")
    return normalize_snapshot(payload)


def refresh_ticker(ticker: str, store: FundamentalsStore | None = None, snapshot: dict | None = None) -> dict:
    store = store or FundamentalsStore()
    ticker = ticker.upper().strip()
    fixture = os.environ.get("QUANTIT_FUNDAMENTALS_FIXTURE", "").strip()
    try:
        if snapshot is None and fixture:
            snapshot = load_fixture(fixture)
            snapshot["ticker"] = ticker or snapshot.get("ticker")
        if snapshot is None:
            snapshot = fetch_latest_snapshot(ticker)
        snapshot = normalize_snapshot(snapshot)
        stored = store.save_snapshot(snapshot)
        store.set_meta("last_error", "")
        view = package_view(stored)
        view["refreshed"] = True
        return view
    except (EdgarUnavailable, ValueError, OSError, Exception) as exc:
        store.set_meta("last_error", str(exc)[:350])
        existing = store.get(ticker)
        view = package_view(existing)
        view["error"] = str(exc)
        view["refreshed"] = False
        if existing is None:
            view["empty_reason"] = str(exc)
        return view


def export_workbook_for(ticker: str, store: FundamentalsStore | None = None, output: str | Path | None = None) -> dict:
    store = store or FundamentalsStore()
    snapshot = store.get(ticker.upper())
    if snapshot is None:
        return {"ok": False, "error": EMPTY_NOTE}
    path = Path(output) if output else default_export_dir() / f"{ticker.upper()}_valuation.xlsx"
    try:
        build_workbook(snapshot, path)
    except WorkbookUnavailable as exc:
        return {"ok": False, "error": str(exc)}
    audit = audit_workbook(path)
    return {"ok": audit.get("ok", False), "path": str(path), "audit": audit}


def local_greeks_sample() -> dict:
    greeks = black_scholes(100, 100, 365, 0.2, rate=0.05, dividend=0.0, side="call")
    return {
        "source": "quantit.research.derivatives",
        "price": greeks.price,
        "delta": greeks.delta,
        "gamma": greeks.gamma,
        "vega": greeks.vega,
        "theta": greeks.theta,
        "note": "示例来自本机公式，不是 gs-quant，也不请求高盛行情。",
    }
