"""Offline contracts for factor research. No live broker or downloads."""
import zipfile

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("lightgbm")
pytest.importorskip("sklearn")
from quantit.research.factor_lab import features, ff3_residual, forecasts, french, simulate, weights


def sample():
    return pd.DataFrame(np.random.default_rng(5).normal(0,.06,(108,25)),
                        index=pd.period_range("2013-01",periods=108,freq="M"))


def test_monthly_features_cannot_see_test_return():
    r = sample()
    cutoff = pd.Period("2020-08",freq="M")
    before = features(r,{},r.notna())
    r.loc[cutoff:] *= -10
    after = features(r,{},r.notna())
    for name in before:
        pd.testing.assert_frame_equal(before[name].loc[:cutoff],after[name].loc[:cutoff])


def test_three_factor_gap_and_return_leakage():
    r = sample()
    ff = r.iloc[:,:4].set_axis(["Mkt-RF","SMB","HML","RF"],axis=1)
    signal = ff3_residual(r,ff)
    assert signal.iloc[-1].notna().sum() >= 20
    shocked = r.copy()
    shocked.iloc[-2:] += 100
    pd.testing.assert_frame_equal(signal,ff3_residual(shocked,ff))


def test_yearly_fit_excludes_december_and_test_year_labels():
    r = sample().loc[:"2020"]
    x = features(r,{},r.notna())
    pred = forecasts(x,r)
    r.loc["2019-12":] *= -1
    for name, result in forecasts(x,r).items():
        pd.testing.assert_frame_equal(result,pred[name])


def test_buffer_freeze_and_cost_accounting():
    score = pd.Series(np.arange(25,0,-1))
    old = score*0.
    old.loc[[0,1,2,5,24]] = .2
    can = score>0
    can[24] = False
    w = weights(score,old,can)
    assert w.sum() == pytest.approx(1)
    assert w[24] == .2 and w[5]>0 and not w[4]
    assert weights(score,old,can,buffer=False)[5] == 0
    dates = pd.period_range("2025-01",periods=2,freq="M")
    prices = pd.DataFrame([score,score],index=dates)
    ret,_ = simulate(prices,prices*0.,prices>0,.001)
    assert ret.turnover.tolist() == pytest.approx([1.,1.])
    assert ret.net.tolist() == pytest.approx([-.001,-.001])
    assert ret.stress.tolist() == pytest.approx([-.002,-.002])


def test_monthly_file_never_merges_equal_and_value_weighted_blocks(tmp_path):
    zpath = tmp_path/"test.zip"
    with zipfile.ZipFile(zpath,"w") as z:
        z.writestr("x.csv","intro\n, A , B\n202510  , 1.3 ,-99.99\n\n202510,10,12\n")
    result = french(zpath)
    assert result.shape == (1,2)
    assert result.A.iloc[0] == pytest.approx(.013)
    assert pd.isna(result.B.iloc[0])


def test_cash_offset_is_not_the_return_denominator():
    from quantit.research.us_returns import reinvest
    dates = pd.date_range("2024-03-01",periods=3)
    # A $10 payout on day 3. Before payment the chart has subtracted $10.
    frame = pd.DataFrame({k:[90.,100.,100.] for k in ["open","high","low","close"]},index=dates)
    nav = reinvest(frame,[{"d":"1900-01-01","f":"1","c":"-10"},{"d":"2024-03-03","f":"1","c":"0"}])
    assert nav.raw_close.tolist() == [100.,110.,100.]
    assert nav.close.tolist() == pytest.approx([100.,110.,110.])


def test_sector_buffer_does_not_turn_into_top_four():
    from scripts.check_sector_etfs import portfolio
    idx = pd.period_range("2024-01",periods=2,freq="M")
    scores = pd.DataFrame([range(11),range(11)],index=idx)
    r = scores*0.
    r.iloc[0,-4] = 2.
    assert portfolio(scores,r).net.iloc[0] == pytest.approx(-.001)
