"""Production and research share the exact durable-business swing target planner."""
from __future__ import annotations
import pandas as pd
from quantit.strategy.base import Strategy
from quantit.research.cn_quality_swing import RangeSwingStrategy
from quantit.data.cn_durable_pool import DURABLE_CANDIDATES
from quantit.data.cn_durable import VERSION, load_snapshot


DEFAULTS={"strategy_mode":"durable_range_v2","stop_loss":.15,"max_name_weight":.12,
    "max_sector_weight":.25,"max_gross":.90,"entry_position":.25,"minimum_amplitude":.25,
    "minimum_drop":.15,"add_gap":.08,"entry_mode":"stabilized","add_mode":"dip",
    "hybrid":False,"aggregate_healthcare":True,"cooldown_days":20,"max_hold_days":365,"turnover_band":.02}


class CNDurableSwingStrategy(RangeSwingStrategy, Strategy):
    """经营韧性与披露风险筛选，区间低位分三笔建仓，按成交均价控制风险。"""
    def __init__(self,panels=None,universe=None,**kwargs):
        options={k:v for k,v in DEFAULTS.items() if k!="strategy_mode"}
        options.update({k:v for k,v in kwargs.items() if k!="strategy_mode"})
        options.pop("require_quality",None)
        self.aggregate_healthcare=options.pop("aggregate_healthcare")
        metadata={s:{**m,"sector":("healthcare" if self.aggregate_healthcare and m["sector"] in {"pharma","medical"} else m["sector"])} for s,m in DURABLE_CANDIDATES.items()}
        super().__init__(universe=universe or tuple(DURABLE_CANDIDATES),metadata=metadata,
            require_quality=True,**options)
        self.panels=panels;self.state={};self.last_diagnostics={}

    def name_cap(self, symbol, row):
        return self.max_name_weight if row.get("quality_tier")=="A" else min(self.max_name_weight,.08)

    def evaluate(self,panels,day,held_weights,state=None):
        targets,state,diagnostics=super().evaluate(panels,day,held_weights,state)
        # Lower resilience names get a smaller budget; risk uncertainty never adds.
        for symbol,info in diagnostics.items():
            f=panels.get(symbol)
            if f is None:continue
            available=f.loc[:day]
            if available.empty:continue
            row=available.iloc[-1]
            tier=row.get("quality_tier","excluded")
            limit=self.max_name_weight if tier=="A" else min(self.max_name_weight,.08)
            targets[symbol]=min(targets.get(symbol,0.),limit)
            held=held_weights.get(symbol,0.)
            if not bool(row.get("risk_ok",False)) and targets[symbol]>held:
                targets[symbol]=held
                info.update(action="blocked",reason=str(row.get("risk_reason","风险证据缺失")))
            if targets[symbol]<held-.003 and info["action"] in {"hold","add"}:
                info.update(action="reduce",reason="经营分档仓位上限收缩")
            info.update(target=targets[symbol],quality_tier=tier,risk_ok=bool(row.get("risk_ok",False)),
                risk_reason=str(row.get("risk_reason","风险证据缺失")),
                discount=float(row.discount) if pd.notna(row.get("discount")) else None)
        state["version"]=VERSION
        return targets,state,diagnostics

    def on_start(self,context):
        self.state={}
        if self.panels is None:self.panels,_=load_snapshot()

    def on_bar(self,context,bar):
        raise RuntimeError("Durable CN needs actual-fill context; use the constrained CN replay/paper runner")


def live_execution_context(positions,trades,prices,equity):
    """Reconstruct weighted cost including buy fees, preserving partially sold cycles.

    Position quantity is authoritative. An incomplete ledger uses the broker's
    adjusted cost and disables further additions to that position.
    """
    ledgers={}
    for t in sorted(trades,key=lambda t:(t.timestamp,t.id)):
        s=t.symbol;st=ledgers.get(s)
        if t.side=="buy":
            if st is None:st={"quantity":0,"average_cost":0.,"first_price":t.price,"buy_count":0,
                "entry_day":str(t.timestamp.date()),"peak_quantity":0}
            st["average_cost"]=(st["average_cost"]*st["quantity"]+t.price*t.quantity+t.commission)/(st["quantity"]+t.quantity)
            st["quantity"]+=t.quantity;st["buy_count"]+=1
            st["last_buy_day"]=str(t.timestamp.date());st["peak_quantity"]=max(st["peak_quantity"],st["quantity"])
            ledgers[s]=st
        elif st:
            st["quantity"]-=t.quantity
            if st["quantity"]<=0:ledgers.pop(s,None)
    result={}
    for p in positions:
        if p.quantity<=0:continue
        st=ledgers.get(p.symbol)
        if not st or st["quantity"]!=p.quantity:
            # Corporate actions / imported positions: broker's adjusted cost is
            # trusted, but incomplete fill history forbids further averaging down.
            st={"quantity":p.quantity,"average_cost":p.avg_cost,"first_price":p.avg_cost,"buy_count":3,
                "entry_day":str(min((lot.acquired_on for lot in p.lots),default=pd.Timestamp.now()).date()),
                "last_buy_day":str(pd.Timestamp.now().date()),"peak_quantity":p.quantity,
                "cost_note":"调整后券商成本；成交链不完整，禁止继续加仓"}
        result[p.symbol]={**st,"price":prices[p.symbol]}
    return {"equity":equity,"positions":result}
