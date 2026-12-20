"""The third stock experiment has no network or paper-account test dependencies."""
import numpy as np
import pandas as pd
import pytest

from quantit.research.strategy_lab import equity_v3 as v3


def sample():
    rng = np.random.default_rng(33)
    changes = rng.normal(0., .01, size=(126, 17))
    volume = rng.lognormal(10., 1., size=changes.shape)
    return changes, volume


def test_peers_are_ex_self_and_excess_path_is_reproducible():
    changes, volume = sample()
    factors, peers = v3.paths(changes, volume)
    residual = changes - changes.mean(axis=1, keepdims=True)
    assert (peers != np.arange(len(peers))[:, None]).all()
    expected = np.argsort(-np.corrcoef(residual.T)[0])[1:13]
    np.testing.assert_array_equal(peers[0], expected)
    trend = residual[:-21].sum(axis=0)
    assert factors["relative"][0] == pytest.approx(trend[0] - trend[expected].mean())
    np.testing.assert_allclose(factors["cohort"] + factors["relative"], trend)
    trimmed = np.sort(residual[:-21,0])[:-3]
    assert factors["steady"][0] == pytest.approx(trimmed.sum() / np.linalg.norm(residual[:-21,0]))
    np.testing.assert_allclose(factors["down_beta"].mean(), 1.)
    assert np.abs(factors["pressure"]).max() <= 1.


def test_unusable_history_fails_without_removing_name():
    changes, volume = sample()
    with pytest.raises(ValueError):
        v3.paths(changes[1:], volume[1:])
    changes[:16, 0] = np.nan
    assert np.isfinite(v3.paths(changes, volume)[0]["steady"]).all()
    changes[16, 0] = np.nan
    with pytest.raises(ValueError):
        v3.paths(changes, volume)


def test_changes_to_future_prices_labels_and_static_sector_do_not_move_scores():
    changes, volume = sample()
    symbols = [f"A{i:02d}" for i in range(changes.shape[1])]
    dates = pd.bdate_range("2020", periods=127)
    prices = pd.DataFrame(np.vstack([changes, changes[0]]), index=dates, columns=symbols)
    amounts = pd.DataFrame(np.vstack([volume, volume[0]]), index=dates, columns=symbols)
    f = pd.DataFrame(dict(symbol=symbols, date=dates[-2], sector="A", ret=.1, vix=20., policy=0.))
    f[v3.equity_data.FEATURES] = np.random.default_rng(19).normal(size=(len(f), 19))
    normal = v3.expand(f, prices, amounts)
    prices.iloc[-1] = 1000
    amounts.iloc[-1] = 0
    revised = v3.expand(f.sample(frac=1., random_state=10).assign(ret=-.5, sector="B"), prices, amounts)
    pd.testing.assert_frame_equal(v3.design(normal), v3.design(revised))
    pd.testing.assert_frame_equal(normal[v3.NEIGHBORS], revised[v3.NEIGHBORS])


def train_frame():
    rng = np.random.default_rng(12)
    days = pd.date_range("2014-01-01", periods=39, freq="MS")
    n = len(days)*16
    df = pd.DataFrame(dict(date=days.repeat(16), symbol=[f"A{i:02d}" for i in range(16)]*len(days),
                           ret=rng.normal(size=n), policy=0., vix=20.))
    df["exit"] = df.date + pd.Timedelta(days=40)
    df[v3.FIELDS] = rng.normal(size=(n, len(v3.FIELDS)))
    df[v3.NEIGHBORS] = np.array([[i-i%16+(i+j+1)%16 for j in range(v3.K)] for i in range(n)])
    return df


def test_tied_maturity_excluded_and_pressure_switch_is_strict():
    rows = train_frame()
    x = v3.design(rows)
    cutoff = rows.exit.unique()[36]
    fit = v3.fit(rows, x, cutoff, v3.FIELDS)
    rows.loc[rows.exit >= cutoff, "ret"] = 100.
    audited = v3.fit(rows, x, cutoff, v3.FIELDS)
    pd.testing.assert_series_equal(fit.coef, audited.coef)
    frame = rows.iloc[-16:]
    for vix, policy, risk in [(25.,0.,False), (24.,1.,True), (25.1,-1.,True)]:
        f = frame.assign(policy=policy, vix=vix)
        features = v3.design(f)
        scores = v3.score(f, features, fit)
        guard = .75*scores["peers"] - .25*features.down_beta if risk else scores["peers"]
        np.testing.assert_allclose(scores["guard"], guard)
    with pytest.raises(ValueError):
        v3.score(frame.assign(peer0=0), x.iloc[-16:], fit)


def test_control_cannot_win_and_ic_sign_is_unflipped():
    paths = {k: pd.DataFrame({"net": [ret, ret]}) for k, ret in
             zip([*v3.CANDIDATES, *v3.CONTROLS], [.04, .03, .02, .3, .2])}
    assert v3.choose(paths)["winner"] == "path"
    f = train_frame()
    f["relative"] = -f.ret
    np.testing.assert_allclose(v3.factor_ic(f).relative, -1)
