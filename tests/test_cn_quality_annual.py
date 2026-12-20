"""Annual experiment isolation and candidate economics."""
import pandas as pd
import pytest
from quantit.research.cn_quality_annual import CycleHarvestStrategy, select_candidate, simulate
from quantit.research.cn_quality import replay
from quantit.strategy.cn_book import CNQualityBookStrategy


def bars(n=20):
    return pd.DataFrame({'open': 10., 'high': 11., 'low': 9., 'close': 10., 'signal_close': 10.,
        'volume': 1e8, 'quality_ok': True, 'quality_reason': 'pass', 'financial_fresh': True,
        'discount': .3, 'upside': .5, 'volatility': .2, 'valuation_spread': .4,
        'stable': True, 'hot': False, 'liquid': True, 'price_valid': True,
        'dividends': 0., 'stock_splits': 1.}, index=pd.bdate_range('2025-01-01',periods=n))


def test_relative_harvest_reduces_small_position_and_does_not_geometrically_repeat():
    f=bars();f['discount']=.07
    p={'000333.SZ':f};s=CycleHarvestStrategy()
    held={'000333.SZ':.03}
    assert CNQualityBookStrategy().evaluate(p,f.index[0],held)[0]['000333.SZ'] == .03
    target,state,_=s.evaluate(p,f.index[0],held)
    assert target['000333.SZ'] == pytest.approx(.02)
    target,state,_=s.evaluate(p,f.index[1],target,state)
    assert target['000333.SZ'] == pytest.approx(.02)
    f['discount']=0.
    target,state,_=s.evaluate(p,f.index[2],target,state)
    assert target['000333.SZ'] == pytest.approx(.01)
    f['discount']=.4
    target,_,_=s.evaluate(p,f.index[10],target,state)
    assert target['000333.SZ'] == pytest.approx(.01)


def test_relative_harvest_cannot_override_risk_exit():
    f=bars();f['discount']=0;f['quality_ok']=False
    target,_,_=CycleHarvestStrategy().evaluate({'000333.SZ':f},f.index[0],{'000333.SZ':.06})
    assert target['000333.SZ'] == 0


def test_benchmark_with_missing_first_bar_waits_instead_of_never_buying():
    f=bars(n=4)
    result=replay({'000333.SZ':f,'510300.SS':f.iloc[1:]},'2025-01-01','2025-01-07',variant='market')
    assert len(result['trades']) == 1
    assert result['trades'][0]['date'] == str(f.index[2].date())


def test_lot_block_is_reported_and_does_not_redistribute():
    f=bars(n=4);f[['open','high','low','close','signal_close']]=1500.
    r=replay({'600519.SS':f},'2025-01-01','2025-01-07',record_details=True)
    assert not r['trades']
    assert r['rejects'][0]['reason']=='目标仓位不足一手'
    assert r['curve'].exposure.max()==0


def test_selection_uses_training_score_and_material_improvement():
    m={'total_return':.02,'max_drawdown':-.02,'fills':10}
    assert select_candidate({'baseline':m,'harvest20':dict(m,total_return=.021)})=='baseline'
    assert select_candidate({'baseline':m,'harvest20':dict(m,total_return=.03)})=='harvest20'
    assert select_candidate({'baseline':m,'harvest20':dict(m,total_return=.20,max_drawdown=-.2)})=='baseline'


def test_future_prices_do_not_change_prior_trades():
    f=bars(n=30);p={'000333.SZ':f}
    end=str(f.index[14].date())
    first=simulate(p,'2025-01-01',end,'harvest20')
    f.loc[f.index[15]:,'close']=10000
    second=simulate(p,'2025-01-01',end,'harvest20')
    assert first['trades']==second['trades']
    pd.testing.assert_frame_equal(first['curve'],second['curve'])
