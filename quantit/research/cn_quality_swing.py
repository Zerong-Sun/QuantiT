"""Research-only range trading: causal channels, filled tranches, actual cost risk.

This module never writes production settings. A price-only control is explicitly
not proof of fundamental quality. Current selected universes have selection bias.
"""
from __future__ import annotations

from copy import deepcopy
import pandas as pd
import numpy as np

from quantit.data.cn_quality_pool import CANDIDATES

EXAMPLES = {
    "000756.SZ": {"name": "新华制药", "sector": "pharma", "model": "industrial"},
    "002241.SZ": {"name": "歌尔股份", "sector": "electronics", "model": "industrial"},
    "603000.SS": {"name": "人民网", "sector": "media", "model": "industrial"},
    "603888.SS": {"name": "新华网", "sector": "media", "model": "industrial"},
}


def range_features(frame, window=252):
    f = frame.copy()
    p = f.signal_close
    history = p.shift(1).rolling(window, min_periods=window)
    f["range_low"], f["range_high"] = history.min(), history.max()
    f["range_position"] = (p - f.range_low) / (f.range_high - f.range_low).replace(0, np.nan)
    f["range_amplitude"] = f.range_high / f.range_low - 1
    f["range_drop"] = 1 - p / f.range_high
    f["bounce"] = p.ge(p.rolling(5).mean()) & p.pct_change(3, fill_method=None).gt(0)
    f["ma20"] = p.rolling(20).mean()
    f["momentum20"] = p.pct_change(20, fill_method=None)
    f["trend60"] = p.rolling(60).mean().pct_change(60, fill_method=None)
    f["floor_change63"] = f.range_low.pct_change(63, fill_method=None)
    # Price-only controls must have the same liquidity and discontinuity checks.
    f["liquid"] = (f.close * f.volume).rolling(60, min_periods=40).median().ge(20_000_000)
    f["price_valid"] = p.gt(0) & p.pct_change(fill_method=None).abs().rolling(20).max().lt(.25)
    return f


class RangeSwingStrategy:
    """Finite three-tranche accumulation, staged exits, no future turning points.

    Fill context is mandatory. Stages advance only after actual buy executions.
    A harvest requests a fixed share count, so it does not geometrically resell
    every day. New risk is allocated by range position, with deterministic ties.
    """
    def __init__(self, entry_mode="stabilized", require_quality=True, hybrid=False,
                 add_mode="dip", stop_loss=.20, max_name_weight=.15,
                 max_sector_weight=.35, max_gross=.90, entry_position=.25,
                 minimum_amplitude=.25, minimum_drop=.15, add_gap=.08,
                 cooldown_days=20, max_hold_days=365, turnover_band=.02,
                 universe=None, metadata=None, regime_guard=False, **kwargs):
        if kwargs:
            raise TypeError(f"Unknown range parameters: {sorted(kwargs)}")
        if not 0 < max_name_weight <= max_sector_weight <= max_gross <= 1:
            raise ValueError("Invalid exposure caps")
        if not 0 < stop_loss <= .30 or add_mode not in {"dip", "confirm", "none"}:
            raise ValueError("Invalid risk/addition policy")
        self.__dict__.update({k:v for k,v in locals().items() if k not in {"self", "kwargs"}})
        self.metadata = metadata or {**CANDIDATES, **EXAMPLES}
        self.universe = tuple(universe or CANDIDATES)
        self.context = None

    def set_execution_context(self, context):
        self.context = deepcopy(context)

    def name_cap(self, symbol, row):
        return self.max_name_weight

    def evaluate(self, panels, day, held_weights, state=None):
        if self.context is None:
            raise ValueError("Actual execution context required for cost-based risk")
        date = pd.Timestamp(day)
        state = deepcopy(state or {})
        states = state.setdefault("names", {})
        targets, diagnostic, opportunities = dict(held_weights), {}, []
        equity = self.context["equity"]
        name_caps = {}
        for symbol in sorted(set(self.universe) | set(held_weights)):
            held = held_weights.get(symbol, 0.)
            st = states.setdefault(symbol, {})
            pos = self.context["positions"].get(symbol)
            f = panels.get(symbol)
            idx = f.index.searchsorted(date, side="right") if f is not None else 0
            if not idx or (date - f.index[idx-1]).days > 7:
                diagnostic[symbol] = {"action":"blocked", "reason":"价格缺失/过期", "target":held}
                continue
            row = f.iloc[idx-1]
            name_caps[symbol] = self.name_cap(symbol, row)
            p, r = float(row.signal_close), float(row.range_position)
            valid = bool(row.price_valid) and np.isfinite(r)
            fresh = bool(row.get("financial_fresh", False))
            quality = bool(row.get("quality_ok", False))
            financial = fresh and quality
            action, reason = "hold", "等待区间低位"
            gain = float(row.close) / pos["average_cost"] - 1 if pos else None
            if pos:
                st["was_held"] = True
                st["peak"] = max(p, st.get("peak", p))
                st["best_gain"] = max(gain, st.get("best_gain", gain))
                risk = gain <= -self.stop_loss
                thesis = self.require_quality and fresh and not quality and not bool(row.get("risk_unknown_only", False))
                age = (date-pd.Timestamp(pos["entry_day"])).days >= self.max_hold_days
                trailing = st["best_gain"] >= .15 and p / st["peak"] - 1 <= -.08
                if risk or thesis or age or trailing or st.get("exit") or symbol not in self.universe:
                    targets[symbol] = 0.
                    st["exit"] = True
                    action = "exit"
                    reason = ("平均成本止损" if risk else "质量失效" if thesis else
                              "持有期限退出" if age else "盈利后回撤退出" if trailing else "继续退出")
                else:
                    tier = max(st.get("harvest", 0),
                        3 if gain >= .32 or (r >= .98 and gain >= .14) else
                        2 if gain >= .22 or (r >= .85 and gain >= .10) else
                        1 if gain >= .12 or (r >= .65 and gain >= .06) else 0)
                    if tier:
                        if "harvest_quantity" not in st:
                            st["harvest_quantity"] = pos["quantity"]
                        remaining = st["harvest_quantity"] * (3-tier)/3
                        # Convert a fixed share target to weight at current close.
                        targets[symbol] = min(held, remaining*float(row.close)/equity)
                        st["harvest"] = tier
                        if tier == 3:
                            st["exit"] = True
                        if targets[symbol] < held - .0001:
                            action, reason = ("exit" if tier==3 else "reduce"), f"本轮持股分批兑现第{tier}档"
            elif st.get("was_held"):
                st.clear()
                st["cooldown_until"] = str((date+pd.Timedelta(days=self.cooldown_days)).date())

            if action == "hold" and not st.get("harvest") and not st.get("exit"):
                gate = valid and bool(row.liquid) and (financial or not self.require_quality)
                if not gate:
                    reason = "财务门槛阻挡" if self.require_quality and not financial else "价格/流动性不足"
                elif date <= pd.Timestamp(st.get("cooldown_until", "1900-01-01")):
                    reason = "退出后冷却"
                elif self.hybrid and not (np.isfinite(row.get("discount", np.nan)) and row.discount >= 0):
                    reason = "混合模型估值高于中枢"
                elif self.regime_guard and not (row.get("trend60", -1) >= -.08 and
                                                row.get("floor_change63", -1) >= -.10):
                    reason = "中期均线或区间下沿持续下移；暂停新增风险"
                elif not pos:
                    eligible = (row.range_amplitude >= self.minimum_amplitude and
                                row.range_drop >= self.minimum_drop and r <= self.entry_position)
                    if eligible and (self.entry_mode == "direct" or bool(row.bounce)):
                        opportunities.append((r, symbol, name_caps[symbol]*.4, "区间低位首笔40%"))
                    elif eligible:
                        reason = "低位等待短期止跌"
                elif self.add_mode != "none" and pos["buy_count"] < 3:
                    stage = pos["buy_count"]
                    gap_ok = (date-pd.Timestamp(pos["last_buy_day"])).days >= 5
                    dip_ok = float(row.close) <= pos["first_price"]*(1-self.add_gap*stage)
                    confirm_ok = bool(row.bounce) and p >= float(row.ma20) and gain >= .02
                    # Confirmation additions still require lower-half channel placement.
                    add = gap_ok and (dip_ok if self.add_mode == "dip" else (dip_ok or confirm_ok))
                    if add and r <= .5:
                        fraction = .35 if stage==1 else .25
                        desired = min(name_caps[symbol], held+name_caps[symbol]*fraction)
                        opportunities.append((r, symbol, desired, f"实际成交后第{stage+1}笔加仓"))
            diagnostic[symbol] = {"action":action, "reason":reason, "target":targets.get(symbol,0.),
                "range_position": r if np.isfinite(r) else None, "floating_return":gain,
                "quality_ok":quality, "financial_fresh":fresh}

        # First reduce existing cap breaches. Then allocate only available room.
        for symbol in targets:
            targets[symbol] = min(name_caps.get(symbol, self.max_name_weight), targets[symbol])
        sectors = {s:self.metadata.get(s, {}).get("sector", "unknown") for s in targets}
        for sector in set(sectors.values()):
            names = [s for s in targets if sectors[s]==sector]
            total = sum(targets[s] for s in names)
            if total > self.max_sector_weight:
                for s in names:
                    targets[s] *= self.max_sector_weight / total
        total = sum(targets.values())
        if total > self.max_gross:
            targets = {s:w*self.max_gross/total for s,w in targets.items()}
        for _, symbol, desired, reason in sorted(opportunities):
            sector = self.metadata[symbol]["sector"]
            used = sum(w for s,w in targets.items() if self.metadata.get(s,{}).get("sector")==sector)
            room = min(self.max_gross-sum(targets.values()), self.max_sector_weight-used)
            target = min(desired, targets.get(symbol,0.)+max(0.,room))
            if target > held_weights.get(symbol,0.)+.005:
                targets[symbol] = target
                diagnostic[symbol].update(action="add", reason=reason)
        for symbol, info in diagnostic.items():
            info["target"] = targets.get(symbol,0.)
            if info["target"] < held_weights.get(symbol,0.)-.003 and info["action"]=="hold":
                info.update(action="reduce", reason="仓位上限收缩")
        return targets, state, diagnostic


def amplitudes(panels, start, end):
    rows = []
    for symbol, f in panels.items():
        p = f.loc[start:end, "signal_close"].dropna()
        if p.empty:
            continue
        runup = p/p.cummin()-1
        top = runup.idxmax()
        bottom = p.loc[:top].idxmin()
        rows.append({"symbol":symbol, "sessions":len(p),
                     "amplitude_high_over_low":float(p.max()/p.min()-1),
                     "chronological_best_runup":float(runup.max()),
                     "trough":str(bottom.date()), "subsequent_peak":str(top.date()),
                     "buy_hold_adjusted":float(p.iloc[-1]/p.iloc[0]-1)})
    return rows
