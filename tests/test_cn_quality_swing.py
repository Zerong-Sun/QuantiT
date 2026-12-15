import pandas as pd
import numpy as np
import pytest

from quantit.research.cn_quality import replay
from quantit.research.cn_quality_swing import RangeSwingStrategy, range_features, amplitudes

SYMBOL="000333.SZ"


def frame(price=100., n=30):
    return pd.DataFrame({"open":price,"close":price,"signal_close":price,"high":price,"low":price,
        "volume":1e8,"stock_splits":1.,"dividends":0.,"range_position":.15,"range_amplitude":.5,
        "range_drop":.3,"quality_ok":True,"financial_fresh":True,"price_valid":True,
        "liquid":True,"bounce":True,"ma20":price,"discount":.2},
        index=pd.bdate_range("2025-01-01",periods=n))


def context(average=100., first=100., qty=600, count=1, price=100.):
    return {"equity":1e6,"positions":{SYMBOL:{"average_cost":average,"first_price":first,
        "quantity":qty,"buy_count":count,"entry_day":"2024-12-01","last_buy_day":"2024-12-01",
        "peak_quantity":qty,"price":price}}}


def test_unfilled_signal_does_not_advance_tranches():
    f=frame(); s=RangeSwingStrategy();s.set_execution_context({"equity":1e6,"positions":{}})
    targets,state,_=s.evaluate({SYMBOL:f},f.index[0],{})
    assert targets[SYMBOL]==pytest.approx(.06)
    targets,_,_=s.evaluate({SYMBOL:f},f.index[10],{},state)
    assert targets[SYMBOL]==pytest.approx(.06)


def test_average_cost_loss_instead_of_first_price_and_add_limit():
    f=frame(85.);s=RangeSwingStrategy(stop_loss=.10)
    s.set_execution_context(context(average=90.,first=100.,price=85.))
    targets,state,d=s.evaluate({SYMBOL:f},f.index[0],{SYMBOL:.06})
    assert targets[SYMBOL]>.06
    assert d[SYMBOL]["floating_return"]==pytest.approx(85/90-1)
    s.set_execution_context(context(average=100.,price=85.))
    assert s.evaluate({SYMBOL:f},f.index[0],{SYMBOL:.06})[0][SYMBOL]==0
    s.set_execution_context(context(average=90.,count=3,price=85.))
    assert s.evaluate({SYMBOL:f},f.index[0],{SYMBOL:.06})[0][SYMBOL]==.06


def test_harvest_fixed_shares_no_geometric_reselling_or_readding():
    f=frame(113.);f["range_position"]=.7;s=RangeSwingStrategy()
    s.set_execution_context(context(qty=600,price=113.))
    target,state,_=s.evaluate({SYMBOL:f},f.index[0],{SYMBOL:.0678})
    assert target[SYMBOL]==pytest.approx(400*113/1e6)
    s.set_execution_context(context(qty=400,price=113.))
    target,state,_=s.evaluate({SYMBOL:f},f.index[1],target,state)
    assert target[SYMBOL]==pytest.approx(400*113/1e6)
    f["close"]=90.;f["signal_close"]=90.;f["range_position"]=.1
    target,_,d=s.evaluate({SYMBOL:f},f.index[2],{SYMBOL:.036},state)
    assert d[SYMBOL]["action"]!="add"
    assert target[SYMBOL]<=.036


def test_quality_failure_exits_and_missing_quality_blocks_only_new_risk():
    f=frame();s=RangeSwingStrategy();s.set_execution_context(context())
    f["quality_ok"]=False
    assert s.evaluate({SYMBOL:f},f.index[0],{SYMBOL:.06})[0][SYMBOL]==0
    f["financial_fresh"]=False
    assert s.evaluate({SYMBOL:f},f.index[0],{SYMBOL:.06})[0][SYMBOL]==.06
    s.set_execution_context({"equity":1e6,"positions":{}})
    assert not s.evaluate({SYMBOL:f},f.index[0],{})[0]


def test_future_extreme_does_not_change_causal_channel_or_prior_fills():
    f=frame(n=300);f["signal_close"]=100+20*np.sin(np.arange(300)/10)
    f[["open","close","high","low"]]=np.repeat(f.signal_close.values[:,None],4,axis=1)
    first=range_features(f,126)
    altered=f.copy();altered.loc[altered.index[280]:,"signal_close"]=10000
    second=range_features(altered,126)
    pd.testing.assert_frame_equal(first.iloc[:280],second.iloc[:280])
    a=replay({SYMBOL:first},str(f.index[140].date()),str(f.index[279].date()),strategy_class=RangeSwingStrategy)
    b=replay({SYMBOL:second},str(f.index[140].date()),str(f.index[279].date()),strategy_class=RangeSwingStrategy)
    assert a["trades"]==b["trades"]
    pd.testing.assert_frame_equal(a["curve"],b["curve"])


def test_amplitude_does_not_treat_early_peak_as_later_profit():
    f=frame(n=4);f["signal_close"]=[150,120,100,110]
    row=amplitudes({SYMBOL:f},"2025-01-01","2025-01-10")[0]
    assert row["amplitude_high_over_low"]==pytest.approx(.5)
    assert row["chronological_best_runup"]==pytest.approx(.1)


def test_execution_ledger_matches_actual_fills_and_split():
    class Probe(RangeSwingStrategy):
        seen=[]
        def evaluate(self,panels,day,held,state=None):
            self.seen.append(self.context)
            i=panels[SYMBOL].index.get_loc(day)
            return ({SYMBOL:.05 if i==0 else .10} if i<2 else held),{},{}
    f=frame(n=6)
    # Gradual enough that the execution limit proxy allows the second purchase.
    f.loc[f.index[2]:,["open","close","signal_close"]]=95.
    f.loc[f.index[4]:,["open","close","signal_close"]]=47.5
    f.loc[f.index[4],"stock_splits"]=2.
    r=replay({SYMBOL:f},str(f.index[0].date()),str(f.index[-1].date()),strategy_class=Probe,record_details=True)
    buys=[t for t in r["trades"] if t["side"]=="buy"]
    average=sum(t["notional"]+t["fee"] for t in buys)/sum(t["quantity"] for t in buys)
    assert Probe.seen[2]["positions"][SYMBOL]["average_cost"]==pytest.approx(average)
    assert Probe.seen[4]["positions"][SYMBOL]["average_cost"]==pytest.approx(average/2)
    assert Probe.seen[4]["positions"][SYMBOL]["buy_count"]==2
    assert r["curve"].cash.min()>=0


def test_aggregate_and_sector_caps():
    f=frame();names=["000333.SZ","000651.SZ","600690.SS"]
    s=RangeSwingStrategy(universe=names,max_name_weight=.15,max_sector_weight=.16,max_gross=.2)
    s.set_execution_context({"equity":1e6,"positions":{}})
    target,_,_=s.evaluate({n:f for n in names},f.index[0],{})
    assert sum(target.values())<=.16+1e-12
    assert all(w<=.15 for w in target.values())


def test_regime_guard_blocks_additions_but_does_not_force_loss_exit():
    f=frame(92.);f["trend60"]=-.12;f["floor_change63"]=-.15
    s=RangeSwingStrategy(regime_guard=True);s.set_execution_context(context(price=92.))
    target,_,d=s.evaluate({SYMBOL:f},f.index[0],{SYMBOL:.06})
    assert target[SYMBOL]==.06
    assert d[SYMBOL]["reason"].startswith("中期均线")


def test_original_filing_version_is_available_before_later_revision():
    from scripts.recover_cn_annual_vintages import original_row, FACTS
    from quantit.data.cn_quality import financial_events
    old=original_row(FACTS[SYMBOL]);new=dict(old,UPDATE_DATE="2026-03-31 00:00:00",KCFJCXSYJLR=old["KCFJCXSYJLR"]*2)
    events=financial_events([new,old],"industrial")
    assert list(events.index)==[pd.Timestamp("2025-03-30"),pd.Timestamp("2026-04-01")]
    assert events.iloc[-1].eps_ttm==pytest.approx(events.iloc[0].eps_ttm*2)
