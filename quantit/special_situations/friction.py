"""Explicit friction model for special-situation spreads. Research only."""

from __future__ import annotations

import os

# Defaults model a US retail ticket: zero commission plus a corporate-action fee.
DEFAULT_COMMISSION_USD = 0.0
DEFAULT_CA_FEE_USD = 25.0
ODD_LOT_SHARES = 99
ROUND_LOT_SHARES = 100


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def commission_usd() -> float:
    return _env_float("QUANTIT_SS_COMMISSION_USD", DEFAULT_COMMISSION_USD)


def corporate_action_fee_usd() -> float:
    return _env_float("QUANTIT_SS_CA_FEE_USD", DEFAULT_CA_FEE_USD)


def modeled_shares(category: str) -> int:
    return ODD_LOT_SHARES if category == "odd_lot" else ROUND_LOT_SHARES


def estimate_friction_usd(category: str, *, commission: float | None = None, ca_fee: float | None = None) -> float:
    """Round-trip commission plus one corporate-action / tender fee."""
    commission = commission_usd() if commission is None else commission
    ca_fee = corporate_action_fee_usd() if ca_fee is None else ca_fee
    return round(2.0 * float(commission) + float(ca_fee), 4)


def spread_metrics(
    *,
    category: str,
    market_price: float | None,
    offer_or_target_price: float | None,
    commission: float | None = None,
    ca_fee: float | None = None,
) -> dict:
    shares = modeled_shares(category)
    friction = estimate_friction_usd(category, commission=commission, ca_fee=ca_fee)
    result = {
        "shares": shares,
        "estimated_friction_usd": friction,
        "gross_spread_pct": None,
        "net_spread_usd": None,
        "net_spread_pct": None,
        "net_spread_note": (
            f"按 {shares} 股估算：双边佣金 {commission_usd() if commission is None else commission:.2f} 美元/边，"
            f"公司行动费 {corporate_action_fee_usd() if ca_fee is None else ca_fee:.2f} 美元，合计摩擦 {friction:.2f} 美元。"
        ),
    }
    if market_price is None or offer_or_target_price is None or market_price <= 0:
        result["net_spread_note"] += " 缺少市价或合约价格，不计算价差。"
        return result
    gross_usd = (float(offer_or_target_price) - float(market_price)) * shares
    net_usd = gross_usd - friction
    cost = float(market_price) * shares
    result["gross_spread_pct"] = round((float(offer_or_target_price) / float(market_price) - 1.0) * 100.0, 4)
    result["net_spread_usd"] = round(net_usd, 4)
    result["net_spread_pct"] = round(net_usd / cost * 100.0, 4) if cost else None
    result["net_spread_note"] += (
        f" 毛价差 {result['gross_spread_pct']:.2f}%，扣摩擦后净额 {net_usd:.2f} 美元"
        f"（{result['net_spread_pct']:.2f}%）。"
    )
    return result
