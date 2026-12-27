"""Opt-in IV and Theta diagnostics for HK warrant research.

Default strategy selection, paper accounts, and active parameters are unchanged.
Callers must request annotation or filtering explicitly.
"""

from __future__ import annotations

from quantit.research.derivatives import warrant_analytics


def annotate_candidate(candidate: dict, *, spot: float, rate: float = 0.03, dividend: float = 0.0) -> dict:
    """Return a copy of *candidate* with observational IV/Greeks fields."""
    row = dict(candidate)
    side = "call" if int(row.get("side", 1)) >= 0 else "put"
    price = row.get("close", row.get("price"))
    ratio = row.get("ratio", row.get("conversion_ratio", 1.0))
    dte = row.get("dte")
    strike = row.get("strike")
    if None in (price, dte, strike) or spot is None:
        row["iv_diagnostic"] = None
        row["theta_diagnostic"] = None
        row["greeks_error"] = "missing spot, strike, dte, or price"
        return row
    try:
        greeks = warrant_analytics(
            spot=spot,
            strike=float(strike),
            dte=float(dte),
            warrant_price=float(price),
            conversion_ratio=float(ratio or 1.0),
            rate=rate,
            dividend=dividend,
            side=side,
        )
    except (TypeError, ValueError) as exc:
        row["iv_diagnostic"] = None
        row["theta_diagnostic"] = None
        row["greeks_error"] = str(exc)
        return row
    row.update(
        iv_diagnostic=greeks.iv,
        delta_diagnostic=greeks.delta,
        gamma_diagnostic=greeks.gamma,
        theta_diagnostic=greeks.theta,
        vega_diagnostic=greeks.vega,
        effective_gearing=greeks.effective_gearing,
        premium_pct=greeks.premium_pct,
        package_price=greeks.package_price,
        greeks_error=None,
    )
    return row


def annotate_candidates(candidates: list[dict], *, spot: float, rate: float = 0.03,
                        dividend: float = 0.0) -> list[dict]:
    return [annotate_candidate(item, spot=spot, rate=rate, dividend=dividend) for item in candidates]


def filter_candidates(
    candidates: list[dict],
    *,
    max_iv: float | None = None,
    max_theta_decay: float | None = None,
    enabled: bool = False,
) -> list[dict]:
    """Read-only candidate filter. Disabled by default so live selection is unchanged."""
    if not enabled:
        return list(candidates)
    kept = []
    for row in candidates:
        iv = row.get("iv_diagnostic")
        theta = row.get("theta_diagnostic")
        if max_iv is not None and iv is not None and iv > max_iv:
            continue
        if max_theta_decay is not None and theta is not None and abs(theta) > max_theta_decay:
            continue
        kept.append(row)
    return kept
