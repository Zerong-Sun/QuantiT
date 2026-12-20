import importlib.util
from pathlib import Path
import pandas as pd
import numpy as np
import pytest
import lab


@pytest.fixture(scope="module")
def panel():
    return lab.Panel()


def test_signal_causal():
    x = pd.DataFrame(np.arange(1.0, 101))
    for n in (11, 21):
        for k in (1, 2):
            pd.testing.assert_frame_equal(
                lab.sg(x, n, k).iloc[:70], lab.sg(x.iloc[:70], n, k)
            )


def test_labels_stop_at_train_end():
    rng = np.random.default_rng(3)
    o = pd.DataFrame(
        rng.random((100, 20)), index=pd.bdate_range("2023-11-01", periods=100)
    )
    fac = {"x": o.copy(), "y": o.shift()}
    a = lab.fit(fac, o, o > 0)
    o.loc["2024":] *= 2
    pd.testing.assert_frame_equal(a, lab.fit(fac, o, o > 0))


def test_strict(panel):
    cfg = lab.Params(
        entry="early", learn=True, hold=10, vol=True, exit="atr", gate="strict"
    )
    nav, tr = lab.run(panel, cfg, "test")
    assert len(tr) > 0 and (tr.signal < tr.entry).all() and (tr.entry < tr.exit).all()
    assert nav["count"].max() <= 5 and (nav.loc[nav.state == 0, "gross"] == 0).all()
    for r in tr.itertuples():
        assert panel.member.at[r.signal, r.code]
        assert panel.reg.loc[r.signal] == r.side
        assert (
            panel.op[panel.time.get_loc(r.entry), panel.codes.index(r.code)] == r.price
        )
    assert np.isclose((1 + nav.ret).prod(), nav.equity.iloc[-1] / 1e6)


def test_v1_parity(panel):
    spec = importlib.util.spec_from_file_location(
        "frozen", lab.ROOT.parent / "hk-scan-20261217/replay.py"
    )
    v = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(v)
    o, c, h, l, vol, m, idx = lab.load()
    frames = []
    for t in c:
        d = pd.DataFrame(
            dict(
                open=o[t], close=c[t], high=h[t], low=l[t], volume=vol[t], dividend=0.0
            )
        )
        f = v.signals(d, v.CFG).assign(code=t)
        f.loc[~m[t], "grade"] = ""
        frames.append(f.loc["2026-09-30":])
    book = {
        str(k.date()): g.set_index("code")
        for k, g in pd.concat(frames).groupby(level=0)
    }
    a, ta, _ = v.simulate(book, v.CFG)
    b, tb = lab.run(panel, lab.Params(), "recent")
    assert ta.code.tolist() == tb.code.tolist()
    np.testing.assert_allclose(a.equity, b.equity, atol=0.001)
