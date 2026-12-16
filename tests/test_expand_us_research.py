import pandas as pd
import pytest

from scripts.expand_us_research import adjusted_input, replay, sector_cap


def test_cash_offset_is_applied_once():
    bars = pd.DataFrame({k:[10.,9.] for k in ("open","high","low","close")},
                        index=pd.date_range("2024-01-01",periods=2))
    adjusted = adjusted_input(bars, [
        {"d":"2024-01-01","f":1,"c":-1},
        {"d":"2024-01-02","f":1,"c":0}])
    assert adjusted.open.tolist()==[9.,9.]
    assert bars.open.tolist()==[10.,9.]


def test_limit_respects_frozen_and_does_not_trade_ineligible():
    w=pd.Series([.2,.2,.2,.2,.2,0.])
    group=pd.Series(["a","a","a","b","c","d"])
    flags=pd.Series([False,True,True,True,True,True])
    bounded=sector_cap(w,flags,group,.35)
    assert bounded.sum()==pytest.approx(1.)
    assert bounded.groupby(group).sum().max()<=.35000001
    assert bounded[0]==.2 and bounded[5]==0
    assert sector_cap(w,flags,group,.25).sum()==pytest.approx(.75)


def test_replay_uses_only_signal_for_current_weights():
    score=pd.DataFrame([list(range(20))]*2)
    y=score*0.
    flags=score.notna()
    group=pd.Series(list("abcde")*4)
    perf,w=replay(score,y,flags,group,.20)
    y.iloc[0,19]=.4
    new_perf,new_w=replay(score,y,flags,group,.20)
    pd.testing.assert_series_equal(w.iloc[0],new_w.iloc[0])
    assert perf.net.iloc[0]==pytest.approx(-.001)
    assert new_perf.net.iloc[0]>0
