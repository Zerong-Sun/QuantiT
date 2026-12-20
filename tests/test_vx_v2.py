"""VX forest tests run without a network, current market data or user's paper ledger."""
from __future__ import annotations

import json
import sqlite3

import numpy as np
import pandas as pd
import pytest

from quantit.research.strategy_lab import vx_v2 as v


def curve(n=180):
    days = pd.bdate_range("2024-01-02", periods=n)
    t = np.arange(n)
    prices = pd.Series(18 + np.sin(t * .28), index=days)
    prices.iloc[101:] += 4.
    exits = prices.copy()
    exits.iloc[101] -= 4.
    return pd.DataFrame(dict(
        settle=prices, exit_settle=exits, volume=1000 + t, days=30,
        ret=exits / prices.shift() - 1, contract=np.where(t < 101, "A", "B"),
        second=prices + 1., third=prices + 1.5
    ), index=days)


def constant_model(profit=.4, adverse=2.):
    leaf = dict(feature=[-2], threshold=[-2.], left=[-1], right=[-1], value=[[profit, adverse]])
    return dict(columns=v.MARKET, trees=[leaf])


def write_weights(root):
    folder = root / "archive"
    folder.mkdir()
    packet = v._encode(dict(models={"market": constant_model()}, winner="risk", through="2023-12-28"))
    digest = v._digest(packet)
    file = folder / f"vx-forest-{digest}.json"
    file.write_bytes(packet)
    (root / "futures-v2.json").write_text(json.dumps(dict(winner="risk", version="fixed", fitSha256=digest)))
    return file


def test_label_does_not_book_roll_jump_or_entry_day():
    x = curve()
    f = v.features(x, with_macro=False)
    sig = f.loc[x.index[96]]
    assert sig.entry == x.index[97] and sig.exit == x.index[98]
    assert sig.mature == x.index[107]
    daily = (x.exit_settle - x.settle.shift()).iloc[98:108]
    assert sig.profit == pytest.approx(-daily.sum())
    assert sig.adverse == pytest.approx(max(0., daily.cumsum().max()))
    assert sig.profit != pytest.approx(x.settle.iloc[97] - x.settle.iloc[107])
    assert f.tail(11)[v.HEADS].isna().all().all()
    assert set(v.MARKET + v.EXTERNAL).isdisjoint(["target", "entry", "exit", "points", *v.HEADS])


def test_no_future_information_on_truncated_histories(tmp_path):
    x = curve()
    model = constant_model()
    f = v.features(x, with_macro=False)
    write_weights(tmp_path)
    for k in ["forest", "risk"]:
        whole = v.signals(f, v.evaluate(f, model), k)
        for i in (67, 98, 101, 102, 160):
            prefix = x.iloc[:i+1]
            latest = v.features(prefix, with_macro=False)
            np.testing.assert_allclose(latest.iloc[-1][v.MARKET].astype(float), f.loc[x.index[i], v.MARKET].astype(float))
            result = v.predict(prefix, tmp_path, k)
            assert result["date"] == str(x.index[i].date())
            assert result["position"] == whole.loc[x.index[i], "position"]
            assert result["score"] == pytest.approx(whole.loc[x.index[i], "score"])
    assert v.predict(x, tmp_path)["winner"] == "risk"
    assert v.predict(x, tmp_path)["position"] == 0
    assert v.predict(x, tmp_path, "forest")["position"] == -1


def test_missing_and_corrupted_inputs_block_scoring(tmp_path):
    x = curve()
    file = write_weights(tmp_path)
    with pytest.raises(ValueError, match="68"):
        v.predict(x.iloc[:67], tmp_path)
    with pytest.raises(ValueError, match="Invalid|Unknown"):
        v.predict(x, tmp_path, "unrecognized")
    bad = x.copy()
    bad.loc[bad.index[-1], "second"] = np.nan
    with pytest.raises(ValueError, match="liquidity"):
        v.predict(bad, tmp_path)
    file.write_bytes(b"{}")
    with pytest.raises(ValueError, match="weights changed"):
        v.predict(x, tmp_path)


def test_crisis_filter_and_ablations_are_separate():
    f = v.features(curve(), with_macro=False)
    model = constant_model(1., 1.)
    f.loc[f.index[-1], ["level", "mom3", "mom5"]] = [20, .01, 4.01]
    score = v.evaluate(f, model)
    assert v.signals(f, score, "brake").position.iloc[-1] == 0
    assert v.signals(f, score, "risk").position.iloc[-1] == 0
    assert v.signals(f, score, "penalty").position.iloc[-1] == -1
    assert v.signals(f, score, "forest").position.iloc[-1] == -1
    assert "brake" not in v.PRIMARY and "penalty" not in v.PRIMARY


def test_fit_roundtrip_and_purge():
    pytest.importorskip("sklearn")
    x = curve(650)
    f = v.features(x, with_macro=False)
    train, test = v.core.split(f, "2026", "2027")
    assert f.mature[train].max() < f.date[test].min()
    record = v.forest_record(f[train], v.MARKET)
    saved = json.loads(v._encode(record))
    assert len(saved["trees"]) == 192
    assert np.isfinite(v.evaluate(f[test], saved)).all().all()


def test_reconcile_against_same_expiry_prices_and_turnover(tmp_path):
    x = curve()
    f = v.features(x, with_macro=False).iloc[:80]
    p = v.vx.replay(f, pd.Series(-1, index=f.index))
    assert p.turnover.sum() == 4  # Open, both sides of the roll, close.
    db = tmp_path / "quotes.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE quotes(date,contract,settle)")
        conn.executemany("INSERT INTO quotes VALUES(?,?,?)", [
            (str(t.date()), r.contract, r.settle) for t,r in x.iterrows()
        ])
        conn.execute("INSERT INTO quotes VALUES(?,?,?)", (str(x.index[101].date()), "A", x.exit_settle.iloc[101]))
    v.audit(p, db)
    p.loc[37, "grossUSD"] += 4_000
    with pytest.raises(ValueError, match="cash flows"):
        v.audit(p, db)
