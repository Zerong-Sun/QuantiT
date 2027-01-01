"""Earnings comparison from filing actuals. Consensus stays blank without a free source."""

from __future__ import annotations

from quantit.fundamentals.notes import CONSENSUS_MISSING


def _pair(values) -> tuple[float | None, float | None]:
    seq = [None if v is None else float(v) for v in (values or [])]
    latest = seq[-1] if seq else None
    prior = seq[-2] if len(seq) >= 2 else None
    return latest, prior


def earnings_comparison(snapshot: dict) -> dict:
    income = snapshot.get("income") or {}
    rows = []
    for key, label in (
        ("revenue", "收入"),
        ("net_income", "净利润"),
        ("da", "折旧摊销"),
    ):
        latest, prior = _pair(income.get(key))
        surprise = None
        if latest is not None and prior not in (None, 0):
            surprise = latest / prior - 1.0
        rows.append({
            "metric": key,
            "label": label,
            "latest_actual": latest,
            "prior_actual": prior,
            "yoy": surprise,
            "consensus": None,
            "beat_miss": None,
        })
    return {
        "rows": rows,
        "consensus_available": False,
        "consensus_note": CONSENSUS_MISSING,
        "source": (snapshot.get("filing") or {}).get("edgar_url") or "",
        "form": (snapshot.get("filing") or {}).get("form"),
        "period": (snapshot.get("filing") or {}).get("period"),
    }
