
import numpy as np
import pandas as pd
import pytest

pytest.importorskip("lightgbm")
pytest.importorskip("sklearn")
from quantit.research.factor_mining import (PURGE, TEST, Signal, candidates,
                                            monthly_ic, opening_flags, quintiles,
                                            select)


def make_data():
    index = pd.period_range("2013-01","2026-10",freq="M")
    return pd.DataFrame(np.random.default_rng(91).normal(0,.05,(len(index),30)),index=index)


def test_all_candidates_use_only_prior_data():
    raw = make_data()
    modified = raw.copy()
    modified.loc[TEST:] *= -5

    def calc(frame):
        extra = dict.fromkeys(["volume","quiet","high","overnight","intraday","rev5"],frame)
        return {s.key:s.values.loc[TEST] for s in candidates(frame,extra,frame.notna())}
    before, after = calc(raw), calc(modified)
    assert len(before) == len(after) == 152
    for key in before:
        pd.testing.assert_series_equal(before[key],after[key])


def test_selection_purge_direction_and_duplicate_exclusion():
    raw = make_data()
    altered = raw.copy()
    altered.loc[PURGE:] *= -1
    signals = [Signal("a","A","first","test","", -raw),
               Signal("b","B","second","test","",raw),
               Signal("c","C","first","test","",raw)]
    stats = select(signals,raw)
    assert stats == select(signals,altered)
    assert stats["a"]["direction"] == -1
    assert stats["a"]["trainN"] == 83
    assert stats["a"]["selected"]
    assert not stats["b"]["selected"] and not stats["c"]["selected"]


def test_monthly_ranks_and_five_buckets():
    raw = make_data()
    assert monthly_ic(-raw, raw).mean() == pytest.approx(-1)
    q,n = quintiles(raw,raw)
    assert q == sorted(q) and n == len(raw)
    tied, count = quintiles(raw*0,raw)
    assert tied == [None]*5 and count == 0
    assert monthly_ic(raw.iloc[:,:14],raw.iloc[:,:14]).dropna().empty


def test_open_flags_do_not_use_end_of_day_volume(tmp_path):
    frame = pd.DataFrame({"open":[100.,111.,103.],"close":[100.,101.,102.],
                          "volume":[1.,2.,0.]},index=pd.to_datetime(["2024-01-31","2024-02-01","2024-03-01"]))
    frame.to_parquet(tmp_path/"cn_600000.SS.parquet")
    observed = pd.DataFrame({"600000.SS":[True]*3},index=frame.index.to_period("M"))
    assert opening_flags(tmp_path,"cn",observed).iloc[:,0].tolist()==[False,False,True]
    pd.testing.assert_frame_equal(opening_flags(tmp_path,"us",observed),observed)
