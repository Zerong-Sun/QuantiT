"""Six-question audit and daily-pick quality gates. No padding."""

from __future__ import annotations

from quantit.special_situations.parse import is_sec_url

AUDIT_KEYS = (
    "q1_market_price",
    "q2_valuation_basis",
    "q3_why_spread_persists",
    "q4_catalyst_timeline",
    "q5_downside_if_wrong",
    "q6_falsifying_evidence",
)
EMPTY_DAY_NOTE = "今日未发现满足硬条件的机会，禁止硬凑"
READ_ONLY_NOTE = "仅供事件研究与人工核验，不触发模拟或实盘交易，不改晋级参数"


def audit_complete(audit: dict | None) -> bool:
    if not isinstance(audit, dict):
        return False
    return all(str(audit.get(key) or "").strip() for key in AUDIT_KEYS)


def build_audit(opportunity: dict) -> dict:
    extracted = opportunity.get("extracted") or {}
    category = opportunity.get("category")
    market = opportunity.get("market_price")
    offer = opportunity.get("offer_or_target_price")
    deadline = opportunity.get("deadline") or opportunity.get("expected_close") or "原文未给出明确日期"
    if market is None:
        q1 = "扫描时未取得可核验市价，禁止用估计价填空。"
    else:
        q1 = f"扫描日可得市价 {market:.4f} 美元。"
    if category == "odd_lot":
        q2 = (
            f"要约收购文件给出的收购价为 {offer} 美元。"
            if offer is not None
            else "要约文件未解析出明确收购价。"
        )
        q3 = "零股优先条款通常只覆盖不足 100 股的持仓，大资金无法按同一条款复制，价差因此可能残留。"
        q4 = f"要约到期或截止日：{deadline}。"
        q5 = "若要约撤回、未满足最低条件或按比例接纳，零股也可能无法按要约价成交，回撤接近买入后的市价波动。"
        clause = extracted.get("odd_lot_clause") or extracted.get("falsifying_clause") or ""
        q6 = f"原文零股或终止条款：{clause}" if clause else "原文未检出可直接证伪的零股优先条款。"
    elif category == "merger_arb":
        q2 = (
            f"已签署交易文件给出的对价为每股 {offer} 美元。"
            if offer is not None
            else "并购文件未解析出明确对价。"
        )
        q3 = "价差通常反映交割条件、监管审批、融资与失败概率，并非无风险折价。"
        q4 = f"预期交割窗口：{deadline}。"
        q5 = extracted.get("downside_clause") or "若交易失败，股价可能回到公告前或独立估值附近，下行可以大于当前价差。"
        clause = extracted.get("falsifying_clause") or extracted.get("deal_clause") or ""
        q6 = f"原文交割或协议条款：{clause}" if clause else "原文未检出可直接证伪的交割条件。"
    else:
        q2 = "被迫抛售的依据是分拆登记、分配日或指数剔除披露，而不是主观估值。"
        q3 = extracted.get("who_must_sell") or "跟踪指数或章程约束的持有人可能必须在窗口内卖出，主动资金未必同步承接。"
        q4 = f"分配、生效或必须卖出的时间：{deadline}。"
        q5 = "若分配取消、指数未剔除或卖压已被提前消化，事件溢价或折价可能消失。"
        clause = extracted.get("falsifying_clause") or extracted.get("distribution_clause") or ""
        q6 = f"原文分配或指数条款：{clause}" if clause else "原文未检出可直接证伪的分配或指数条款。"
    return {
        "q1_market_price": q1,
        "q2_valuation_basis": q2,
        "q3_why_spread_persists": q3,
        "q4_catalyst_timeline": q4,
        "q5_downside_if_wrong": q5,
        "q6_falsifying_evidence": q6,
    }


def qualifies_daily_pick(opportunity: dict) -> bool:
    if opportunity.get("status") != "candidate":
        return False
    if not is_sec_url(str(opportunity.get("source_url") or "")):
        return False
    if not str(opportunity.get("ticker") or "").strip():
        return False
    if not audit_complete(opportunity.get("audit")):
        return False
    net = opportunity.get("net_spread_pct")
    if isinstance(net, (int, float)) and net > 0:
        return True
    extracted = opportunity.get("extracted") or {}
    if opportunity.get("category") == "forced_selling" and extracted.get("concrete_catalyst"):
        return True
    return False


def select_daily_pick(opportunities: list[dict]) -> dict | None:
    qualified = [row for row in opportunities if qualifies_daily_pick(row)]
    if not qualified:
        return None

    def rank(row: dict) -> tuple:
        net = row.get("net_spread_pct")
        net_score = float(net) if isinstance(net, (int, float)) else -1e9
        forced = 1 if row.get("category") == "forced_selling" else 0
        return (net_score, forced, row.get("ticker") or "")

    return max(qualified, key=rank)
