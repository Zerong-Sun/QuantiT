import json

import pandas as pd
import pytest

from quantit.research import futures_data as vx


def test_curve_marks_old_leg_then_opens_new_one():
    days = ["2018-02-06", "2018-02-07", "2018-02-08"]
    months = ["2018-02-14", "2018-03-21", "2018-04-18", "2018-05-16"]
    marks = [[20, 25, 28, 30], [22, 30, 32, 33], [19, 27, 29, 30]]
    rows = [(d, m, px, 1, 0, 0) for d, prices in zip(days, marks) for m, px in zip(months, prices)]
    data = vx._curve(months, rows, days)
    assert data.roll.tolist() == [False, True, False]
    assert data.exit_settle.tolist() == [20, 22, 27]
    assert data.settle.tolist() == [20, 30, 27]
    assert pd.isna(data.ret.iloc[0])
    assert data.ret.iloc[1:].tolist() == pytest.approx([0.1, -0.1])
    # Losing the outgoing leg on roll day must not silently select another month.
    with pytest.raises(ValueError, match="Missing VX quote"):
        vx._curve(months, rows[:4] + rows[5:], days)


def test_validate_identity_and_order():
    header = b"Trade Date,Futures,Settle,Change,Total Volume,Open Interest\n"
    q = b"2018-02-14,G (Feb 2018),22,1,50,12\n"
    for body in [q + q, q.replace(b"G ", b"F "), q.replace(b"22", b"NaN")]:
        with pytest.raises(ValueError):
            vx._read_contract("2018-02-14", header + body, "2018-02-15")


def test_offline_snapshot_rebuild_and_atomic_failure(tmp_path):
    cache = tmp_path / "vx"
    cache.mkdir()
    path = tmp_path / "vx.db"
    (cache / "asof.txt").write_text("2013-05-21")
    (cache / "cfevoloi.csv").write_text(
        "header\nDate,VOLATILITY INDEX VOLUME\n5/20/2013,110\n5/21/2013,130\n"
    )
    contracts = {"2013": []}
    for day, name in [("05-22", "K (May"), ("06-19", "M (Jun"), ("07-17", "N (Jul"), ("08-21", "Q (Aug")]:
        expiry = "2013-" + day
        contracts["2013"].append({"duration_type": "M", "futures_root": "VX", "expire_date": expiry})
        (cache / f"{expiry}.csv").write_text(
            "Trade Date,Futures,Settle,Change,Total Volume,Open Interest\n"
            f"2013-05-20,{name} 2013),20,1,20,5\n2013-05-21,{name} 2013),21,1,25,5\n"
        )
    (cache / "VX.json").write_text(json.dumps(contracts))
    info = vx.build_vx(path, offline=True)
    assert info["sessions"] == 2 and info == vx.vx_info(path)
    frame = vx.load_vx(path)
    assert frame.ret.iloc[-1] == pytest.approx(0.05)
    assert frame.contract.iloc[-1] == "2013-06-19"
    (cache / "2013-06-19.csv").write_text("invalid")
    with pytest.raises(ValueError):
        vx.build_vx(path, offline=True)
    pd.testing.assert_frame_equal(frame, vx.load_vx(path))


def test_no_bridge_over_missing_session():
    volume = b"header\nDate,VOLATILITY INDEX VOLUME\n5/20/2013,20\n5/21/2013,30\n"
    with pytest.raises(ValueError, match="session mismatch"):
        vx._sessions(volume, {"2013-05-20", "2013-05-22"}, "2013-05-22")
