"""Default DCF assumptions and a display-side evaluation. Excel remains formula-driven."""

from __future__ import annotations


def _last(values) -> float | None:
    for item in reversed(list(values or [])):
        if item is not None:
            return float(item)
    return None


def _ratio(numer, denom, default: float) -> float:
    if numer is None or denom in (None, 0):
        return default
    return float(numer) / float(denom)


def default_assumptions(snapshot: dict) -> dict:
    income = snapshot.get("income") or {}
    balance = snapshot.get("balance") or {}
    cashflow = snapshot.get("cashflow") or {}
    revenue = _last(income.get("revenue"))
    ebit = None
    rev_last = _last(income.get("revenue"))
    cogs_last = _last(income.get("cogs"))
    opex_last = _last(income.get("opex"))
    if rev_last is not None and cogs_last is not None and opex_last is not None:
        ebit = rev_last - cogs_last - opex_last
    tax = _last(income.get("tax"))
    ebt = None
    interest = _last(income.get("interest"))
    if ebit is not None and interest is not None:
        ebt = ebit - interest
    da = _last(income.get("da"))
    capex = _last(cashflow.get("capex"))
    debt = _last(balance.get("long_term_debt")) or 0.0
    cash = _last(balance.get("cash")) or 0.0
    equity = _last(balance.get("equity")) or 0.0
    growth = 0.05
    revenues = [v for v in (income.get("revenue") or []) if v is not None]
    if len(revenues) >= 2 and revenues[-2]:
        growth = revenues[-1] / revenues[-2] - 1.0
    fade = [max(min(growth, 0.12), -0.05)]
    for step in (0.01, 0.01, 0.01, 0.005):
        fade.append(max(fade[-1] - step, 0.025))
    tax_rate = _ratio(tax, ebt, 0.21)
    tax_rate = min(max(tax_rate, 0.0), 0.35)
    kd = _ratio(interest, debt if debt else None, 0.05)
    return {
        "risk_free": 0.04,
        "beta": 1.0,
        "erp": 0.05,
        "pretax_cost_debt": kd if kd > 0 else 0.05,
        "tax_rate": tax_rate,
        "book_equity": equity,
        "total_debt": debt,
        "cash": cash,
        "terminal_growth": 0.025,
        "shares": snapshot.get("shares"),
        "ebit_margin": _ratio(ebit, revenue, 0.15),
        "da_pct": _ratio(da, revenue, 0.04),
        "capex_pct": _ratio(abs(capex) if capex is not None else None, revenue, 0.05),
        "nwc_pct": 0.02,
        "growth": fade,
        "last_revenue": revenue,
        "notes": [
            "无风险利率、Beta 与股权风险溢价是可改假设，不是实时行情。",
            "当前股价若无免费来源则留空，不编造。",
        ],
    }


def evaluate_dcf(snapshot: dict, assumptions: dict | None = None) -> dict:
    assumptions = assumptions or default_assumptions(snapshot)
    revenue = assumptions.get("last_revenue")
    if revenue is None:
        return {"ok": False, "error": "缺少最近一年收入，无法做现金流折现。", "implied_price": None}
    ke = assumptions["risk_free"] + assumptions["beta"] * assumptions["erp"]
    tax = assumptions["tax_rate"]
    kd = assumptions["pretax_cost_debt"] * (1.0 - tax)
    net_debt = (assumptions.get("total_debt") or 0.0) - (assumptions.get("cash") or 0.0)
    equity = assumptions.get("book_equity") or 0.0
    if net_debt <= 0 or equity + net_debt == 0:
        wacc = ke
    else:
        wacc = ke * equity / (equity + net_debt) + kd * net_debt / (equity + net_debt)
    g_term = assumptions["terminal_growth"]
    rows = []
    prev = float(revenue)
    ufcfs = []
    for i, growth in enumerate(assumptions["growth"], start=1):
        rev = prev * (1.0 + float(growth))
        ebit = rev * float(assumptions["ebit_margin"])
        tax_paid = ebit * tax if ebit > 0 else 0.0
        nopat = ebit - tax_paid
        da = rev * float(assumptions["da_pct"])
        capex = rev * float(assumptions["capex_pct"])
        dnwc = (rev - prev) * float(assumptions["nwc_pct"])
        ufcf = nopat + da - capex - dnwc
        period = i - 0.5
        df = 1.0 / ((1.0 + wacc) ** period)
        rows.append({
            "year": i,
            "revenue": rev,
            "ebit": ebit,
            "nopat": nopat,
            "da": da,
            "capex": capex,
            "delta_nwc": dnwc,
            "ufcf": ufcf,
            "period": period,
            "discount_factor": df,
            "pv": ufcf * df,
        })
        ufcfs.append(ufcf)
        prev = rev
    if wacc <= g_term:
        return {"ok": False, "error": "WACC 必须高于永续增长率。", "wacc": wacc, "implied_price": None, "projection": rows}
    terminal_fcf = ufcfs[-1] * (1.0 + g_term)
    terminal_value = terminal_fcf / (wacc - g_term)
    pv_tv = terminal_value / ((1.0 + wacc) ** 4.5)
    pv_fcf = sum(row["pv"] for row in rows)
    ev = pv_fcf + pv_tv
    equity_value = ev - net_debt
    shares = assumptions.get("shares")
    implied = None if not shares else equity_value / float(shares)
    tv_share = None if ev == 0 else pv_tv / ev
    return {
        "ok": True,
        "cost_of_equity": ke,
        "wacc": wacc,
        "net_debt": net_debt,
        "pv_fcf": pv_fcf,
        "terminal_value": terminal_value,
        "pv_terminal": pv_tv,
        "enterprise_value": ev,
        "equity_value": equity_value,
        "shares": shares,
        "implied_price": implied,
        "tv_share_of_ev": tv_share,
        "projection": rows,
        "market_price": None,
        "market_price_note": "未接入付费行情终端；当前股价留空。",
    }
