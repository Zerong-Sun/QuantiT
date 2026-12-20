import numpy as np
import pandas as pd
from replay import CFG, load, signals, ranked, simulate


def test_priority():
    x = pd.DataFrame(
        {
            "grade": ["B+", "A", "AA", "A+", "AA"],
            "strength": [1, 1, 0.1, 1, 0.2],
            "liq": [100] * 5,
        },
        index=pd.Index(list("abcde"), name="code"),
    )
    assert ranked(x, CFG).code.tolist() == list("ecdba")


def test_split_and_cutoff():
    c = np.linspace(70, 100, 80)
    x = pd.DataFrame(dict(close=c, dividend=0.0, low=c - 0.2, high=c + 0.1, volume=1e7))
    y = x.copy()
    y.loc[69, "dividend"] = c[68] * 0.02
    y.loc[69:, ["close", "high", "low"]] *= 0.98
    np.testing.assert_allclose(
        signals(y, CFG).short_slope, signals(x, CFG).short_slope, atol=1e-9
    )
    pd.testing.assert_frame_equal(signals(y.iloc[:72], CFG), signals(y, CFG).iloc[:72])


def test_ledger():
    book, _ = load()
    a, t, h = simulate(book, CFG)
    assert len(a) == 54 and a.positions.max() <= 5
    assert len(h) == 5 and len(t) == 70
    assert (t.entry > t.signal).all() and (t.exit > t.entry).all()
    assert np.isclose(a.equity.iloc[-1], CFG["capital"] + t.pnl.sum() + h.pnl.sum())
    short, _, _ = simulate({d: x for d, x in book.items() if d < max(book)}, CFG)
    pd.testing.assert_frame_equal(a.iloc[:-1], short)
    for r in pd.concat([t, h]).itertuples():
        assert book[r.signal].at[r.code, "grade"] == r.grade
        assert book[r.entry].at[r.code, "open"] == r.price
