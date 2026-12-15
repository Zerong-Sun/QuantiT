"""Quality-gated, valuation-driven CN swing strategy shared by paper and research."""
from __future__ import annotations

from copy import deepcopy
import inspect
import math

import pandas as pd

from quantit.data.cn_quality import load_panels
from quantit.data.cn_quality_pool import CANDIDATES
from quantit.research.universes import CN_QUALITY
from quantit.strategy.base import Context, Strategy, rebalance_to_weights

VERSION = "quality-value-v1"


def config_params(config: dict) -> dict:
    """Do not reinterpret legacy momentum parameters as value-strategy parameters."""
    allowed = set(inspect.signature(CNQualityBookStrategy).parameters) - {"panels", "universe"}
    return {k: v for k, v in config.items() if k in allowed}


class CNQualityBookStrategy(Strategy):
    """Five-year financial gate, dynamic valuation anchor, staged entries/exits.

    Review entries weekly; risk exits daily. No required market exposure, no
    leverage, no fixed yearly trading quota. Missing financial evidence blocks
    new risk. Each symbol exposes the actual gate/decision reason.
    """
    def __init__(self, entry_discount: float = .20, tranche_gap: float = .08,
                 max_name_weight: float = .10, max_sector_weight: float = .25,
                 max_gross: float = .80, rebalance_days: int = 5,
                 entry_mode: str = "stabilized", min_upside: float = .20,
                 min_vol: float = .12, max_vol: float = .55,
                 min_spread: float = .20, stop_loss: float = .22,
                 trailing_stop: float = .12, max_hold_days: int = 365,
                 cooldown_days: int = 30, turnover_band: float = .08,
                 cash_buffer: float = .98, universe: tuple[str, ...] | None = None,
                 panels: dict[str, pd.DataFrame] | None = None) -> None:
        for key, value in locals().copy().items():
            if key not in {"self", "panels", "universe"}:
                setattr(self, key, value)
        if entry_mode not in {"direct", "stabilized"}:
            raise ValueError("entry_mode must be direct or stabilized")
        if not 0 < max_name_weight <= max_sector_weight <= max_gross <= 1:
            raise ValueError("Require 0 < name cap <= sector cap <= gross cap <= 1")
        if not 0 < entry_discount < entry_discount + 2 * tranche_gap < .8:
            raise ValueError("Invalid entry discount ladder")
        if not 0 < stop_loss < 1 or not 0 < trailing_stop < 1 or not 0 < min_vol < max_vol:
            raise ValueError("Invalid risk limits")
        if rebalance_days < 1 or max_hold_days < 1 or cooldown_days < 0 or min_upside < 0 or min_spread < 0:
            raise ValueError("Invalid review horizon or opportunity hurdle")
        self.universe = universe if universe is not None else CN_QUALITY
        self.panels = panels
        self.state: dict = {}
        self.last_diagnostics: dict = {}

    def evaluate(self, panels: dict[str, pd.DataFrame], day, held_weights: dict[str, float], state: dict | None = None):
        """Pure target planner. Weights reflect actual fills, state tracks decisions.

        Current/future rows are excluded by caller's completed-session date.
        Absent data never becomes an implicit zero-weight liquidation request.
        """
        date = pd.Timestamp(day).normalize()
        state = deepcopy(state or {})
        states = state.setdefault("names", {})
        last_review = pd.Timestamp(state.get("last_review", "1900-01-01"))
        elapsed = max((int(((f.index > last_review) & (f.index <= date)).sum()) for f in panels.values()), default=0)
        review = "last_review" not in state or elapsed >= self.rebalance_days
        targets = dict(held_weights)
        diagnostics = {}
        for symbol in sorted(set(self.universe) | set(held_weights)):
            held = max(0.0, held_weights.get(symbol, 0.0))
            st = states.setdefault(symbol, {"stage": 0})
            if symbol not in self.universe and held > .001:
                targets[symbol] = 0.0
                st.update(stage=0, exiting=True, exit_requested=True)
                diagnostics[symbol] = {"action": "exit", "reason": "移出当前候选池；等待可成交报价退出", "target": 0.0}
                continue
            frame = panels.get(symbol)
            pos = frame.index.searchsorted(date, side="right") if frame is not None else 0
            reason, action = "等待周度评估", "hold"
            if pos == 0 or (date - frame.index[pos - 1]).days > 7:
                diagnostics[symbol] = {"action": "blocked", "reason": "价格或财务面板缺失/过期；不增加风险", "target": held}
                continue
            row = frame.iloc[pos - 1]
            def number(key, default=float("nan")):
                try:
                    return float(row.get(key, default))
                except (TypeError, ValueError):
                    return default
            px = number("signal_close", number("close"))
            fresh = bool(row.get("financial_fresh", False))
            quality = bool(row.get("quality_ok", False))
            valid = bool(row.get("price_valid", False)) and math.isfinite(px) and px > 0
            discount = number("discount")
            if held > .001 and valid:
                st.setdefault("entry", px)
                st.setdefault("entry_day", str(date.date()))
                start = frame.index.searchsorted(pd.Timestamp(st["entry_day"]))
                prices_since_entry = frame.iloc[start:pos]["signal_close"]
                if not prices_since_entry.empty:
                    st["entry"] = float(prices_since_entry.iloc[0])
                    st["peak"] = float(prices_since_entry.max())
                else:
                    st["peak"] = max(st.get("peak", px), px)
                st["stage"] = max(1, int(st.get("stage", 0)))
                loss = px / st["entry"] - 1
                drawdown = 1 - px / st["peak"]
                aged = (date - pd.Timestamp(st["entry_day"])).days >= self.max_hold_days
                thesis_broken = fresh and not quality
                risk_exit = loss <= -self.stop_loss or (st["peak"] / st["entry"] >= 1.08 and drawdown >= self.trailing_stop)
                if st.get("exit_requested") or symbol not in self.universe or thesis_broken or risk_exit or aged:
                    targets[symbol] = 0.0
                    st.update(stage=0, exiting=True, exit_requested=True, cooldown_until=str((date + pd.Timedelta(days=self.cooldown_days)).date()))
                    reason = "质量门槛失效" if thesis_broken else ("持有期限复核退出" if aged else "价格风险退出/移出池")
                    action = "exit"
                elif math.isfinite(discount) and discount <= -.10:
                    targets[symbol] = 0.0
                    st.update(stage=0, exiting=True, exit_requested=True, cooldown_until=str((date + pd.Timedelta(days=self.cooldown_days)).date()))
                    action, reason = "exit", "估值超过合理中枢10%，退出"
                elif math.isfinite(discount) and discount <= 0 and held > self.max_name_weight / 3 + .003:
                    targets[symbol] = min(held, self.max_name_weight / 3)
                    st.update(stage=1, exiting=True)
                    action, reason = "reduce", "估值修复到中枢，保留末档跟踪"
                elif math.isfinite(discount) and discount <= .08 and held > self.max_name_weight * 2 / 3 + .003:
                    targets[symbol] = min(held, self.max_name_weight * 2 / 3)
                    st.update(stage=2, exiting=True)
                    action, reason = "reduce", "折价收窄至8%，先减一档"
            if held <= .001:
                # Clear old trade anchors only after actual liquidation.
                for key in ("entry", "entry_day", "peak"):
                    st.pop(key, None)
                if st.get("exiting"):
                    st.setdefault("cooldown_until", str((date + pd.Timedelta(days=self.cooldown_days)).date()))
                    if date > pd.Timestamp(st["cooldown_until"]):
                        st.update(stage=0, exiting=False, exit_requested=False)
            if action == "hold" and review:
                opportunity = (fresh and quality and valid and bool(row.get("liquid", False))
                               and not bool(row.get("hot", True))
                               and self.min_vol <= number("volatility") <= self.max_vol
                               and number("valuation_spread") >= self.min_spread
                               and number("upside") >= self.min_upside and discount >= self.entry_discount)
                if not fresh:
                    reason = "财报未更新或缺失；保留原风险退出规则"
                elif not quality:
                    reason = str(row.get("quality_reason", "质量未达标"))
                elif not opportunity:
                    reasons = []
                    if not valid: reasons.append("价格异常或历史不足")
                    if not bool(row.get("liquid", False)): reasons.append("成交额不足")
                    if bool(row.get("hot", True)): reasons.append("近期过热或历史极端涨跌频繁")
                    vol = number("volatility")
                    if not math.isfinite(vol): reasons.append("缺少波动率历史")
                    elif vol < self.min_vol: reasons.append("波动低于波段门槛")
                    elif vol > self.max_vol: reasons.append("波动超过风险上限")
                    if not math.isfinite(discount): reasons.append("缺少至少两年估值历史")
                    elif discount < self.entry_discount: reasons.append(f"模型折价未达{self.entry_discount:.0%}")
                    if number("valuation_spread") < self.min_spread: reasons.append("历史估值波段空间不足")
                    if number("upside") < self.min_upside: reasons.append("修复空间不足")
                    reason = "；".join(reasons) or "估值或价格证据不足"
                elif self.entry_mode == "stabilized" and not bool(row.get("stable", False)):
                    reason = "估值有吸引力，等待价格企稳"
                elif st.get("exiting") or date <= pd.Timestamp(st.get("cooldown_until", "1900-01-01")):
                    reason = "本轮减仓或退出冷却期"
                else:
                    desired = sum(discount >= self.entry_discount + k * self.tranche_gap for k in range(3))
                    stage = int(st.get("stage", 0))
                    if desired > stage:
                        stage += 1  # at most one tranche per review, never unlimited averaging down
                        st["stage"] = stage
                    if stage > 0 and desired > 0:
                        target = self.max_name_weight * stage / 3
                        if target > held + .003:
                            targets[symbol] = target
                            action, reason = "add", f"质量合格，折价{discount:.1%}，第{stage}/3档"
            diagnostics[symbol] = {"action": action, "reason": reason, "target": targets.get(symbol, 0),
                "quality_ok": quality, "financial_fresh": fresh,
                "discount": discount if math.isfinite(discount) else None,
                "volatility": number("volatility") if math.isfinite(number("volatility")) else None,
                "sector": CANDIDATES.get(symbol, {}).get("sector", "unknown")}
        # Caps are reductions only: never redistribute missing/rounded weights.
        sectors = {}
        for symbol in targets:
            targets[symbol] = min(max(0, targets[symbol]), self.max_name_weight)
            sector = CANDIDATES.get(symbol, {}).get("sector", "unknown")
            sectors.setdefault(sector, []).append(symbol)
        for names in sectors.values():
            total = sum(targets[s] for s in names)
            if total > self.max_sector_weight:
                for s in names:
                    targets[s] *= self.max_sector_weight / total
        total = sum(targets.values())
        if total > self.max_gross:
            targets = {s: w * self.max_gross / total for s, w in targets.items()}
        for s in diagnostics:
            final = targets.get(s, 0.0)
            if final < held_weights.get(s, 0) - .003 and diagnostics[s]["action"] == "hold":
                diagnostics[s].update(action="reduce", reason="组合风险上限收缩")
            diagnostics[s]["target"] = final
        if review:
            state["last_review"] = str(date.date())
        state["version"] = VERSION
        return targets, state, diagnostics

    def on_start(self, context: Context) -> None:
        self.state = {}
        if self.panels is None:
            self.panels = load_panels()

    def on_bar(self, context: Context, bar: pd.Series) -> None:
        if context.current_date is None:
            return
        equity = context.portfolio.equity(context.prices)
        held = {s: p.quantity * context.prices.get(s, 0) / equity for s, p in context.portfolio.positions.items() if p.quantity > 0} if equity > 0 else {}
        targets, self.state, self.last_diagnostics = self.evaluate(self.panels or {}, context.current_date, held, self.state)
        rebalance_to_weights(context, targets, turnover_band=self.turnover_band, cash_buffer=self.cash_buffer)
