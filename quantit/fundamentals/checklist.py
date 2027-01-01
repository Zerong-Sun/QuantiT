"""Deterministic bull/bear checklist. Inspired by independent challenge, not a trading team."""

from __future__ import annotations


def _last(values):
    for item in reversed(list(values or [])):
        if item is not None:
            return float(item)
    return None


def _prev(values):
    seq = [v for v in (values or []) if v is not None]
    return float(seq[-2]) if len(seq) >= 2 else None


def bull_bear_checklist(snapshot: dict, dcf: dict, audit: dict) -> dict:
    income = snapshot.get("income") or {}
    balance = snapshot.get("balance") or {}
    cashflow = snapshot.get("cashflow") or {}
    rev, prev_rev = _last(income.get("revenue")), _prev(income.get("revenue"))
    ni, prev_ni = _last(income.get("net_income")), _prev(income.get("net_income"))
    cfo = _last(cashflow.get("cfo"))
    debt, prev_debt = _last(balance.get("long_term_debt")), _prev(balance.get("long_term_debt"))
    bull = [
        {"id": "revenue_up", "label": "收入同比上升", "pass": bool(rev is not None and prev_rev not in (None, 0) and rev > prev_rev)},
        {"id": "profit_up", "label": "净利润同比上升", "pass": bool(ni is not None and prev_ni is not None and ni > prev_ni)},
        {"id": "cfo_positive", "label": "经营现金流为正", "pass": bool(cfo is not None and cfo > 0)},
        {"id": "bs_balances", "label": "资产负债表平衡", "pass": bool(audit.get("bs_balanced"))},
        {"id": "cash_tie", "label": "现金勾稽成立", "pass": bool(audit.get("cash_tied"))},
    ]
    bear = [
        {"id": "revenue_down", "label": "收入同比下降或无法比较", "flag": not bull[0]["pass"]},
        {"id": "debt_up", "label": "长期债务上升", "flag": bool(debt is not None and prev_debt is not None and debt > prev_debt)},
        {"id": "audit_fail", "label": "公式或勾稽未通过", "flag": not bool(audit.get("ok"))},
        {"id": "tv_heavy", "label": "终值占企业价值超过 75%", "flag": bool((dcf.get("tv_share_of_ev") or 0) > 0.75)},
        {"id": "no_consensus", "label": "没有免费一致预期，不能做超预期判断", "flag": True},
    ]
    return {
        "note": "这是根据已载入报表做的只读正反清单，用来挑刺买入理由。它不是交易信号，也不改回测或晋级门槛。",
        "bull": bull,
        "bear": bear,
        "factor_catalog": {
            "label": "因子目录仍以本机因子研究室为准",
            "href": "/factor-lab",
            "note": "未导入外部 478 因子库，避免替换已发布验证窗口。",
        },
    }
