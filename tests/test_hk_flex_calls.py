"""Offline timing and sample checks for the matched exchange call study."""
import pandas as pd
import pytest

from quantit.research.hk_matrix import flex_calls as flex


def test_stop_and_trailing_are_decided_at_prior_close_not_at_sell_price():
    # An exact 15% fall observed at T+1 can first be sold at T+2.
    p = [.20, .17, .22] + [.35] * 11
    assert flex._exit(p, "flex10") == ("stop", 2, 2, .22)
    assert flex._exit(p, "fixed3") == ("limit", 3, 3, .35)
    assert flex._exit(p, "fixed10") == ("limit", 10, 10, .35)
    # +25% then -10% at the next observed close. A missing mark cannot update the peak.
    p = [.20, .25, None, .225, .19] + [.20] * 9
    assert flex._exit(p, "flex10") == ("trail", 4, 4, .19)
    p[3] = .17
    assert flex._exit(p, "flex10") == ("stop", 4, 4, .19)


def test_clock_runs_during_missing_marks_and_never_exits_after_grace_period():
    p = [.2] + [None] * 12 + [.16]
    assert flex._exit(p, "flex10") == ("limit", 10, 13, .16)
    assert flex._exit(p, "fixed10") == ("limit", 10, 13, .16)
    assert flex._exit(p, "fixed3") == ("limit", 3, None, 0.)
    p[9] = .15
    assert flex._exit(p, "flex10") == ("stop", 10, 13, .16)
    p[13] = None
    assert flex._exit(p, "flex10") == ("stop", 10, None, 0.)


def test_first_trigger_survives_rebound_and_can_expire_before_horizon():
    p = [.2, .3, .25, None, None, None, .36] + [.2] * 7
    assert flex._exit(p, "flex10") == ("trail", 3, 6, .36)
    p[6] = None
    assert flex._exit(p, "flex10") == ("trail", 3, None, 0.)
    assert flex._exit(p, "fixed10") == ("limit", 10, 10, .2)


def test_shared_t_plus_13_filter_no_entry_and_checked_fixed_three():
    dates = pd.bdate_range("2026-01-02", periods=15).strftime("%Y-%m-%d")
    key = "27000/2025-10-15"
    base = dict(model="m", day=dates[0], symbol="0700.HK", contract=key,
                entry_day=dates[1], entry_px=.2, status="closed", exit_day=dates[4],
                net_50=.18 * .995 / (.2 * 1.005) - 1, net_150=.18 * .985 / (.2 * 1.015) - 1,
                net_300=.18 * .97 / (.2 * 1.03) - 1)
    sample = pd.DataFrame([base, {**base, "day": dates[1]},  # not enough tail
                           {**base, "contract": "27001/2025-10-15",
                            "status": "no_entry", "entry_px": None, "entry_day": None,
                            "exit_day": None, "net_50": None, "net_150": None, "net_300": None}])
    quotes = {("0700.HK", key, 1): .2, ("0700.HK", key, 2): .17,
              ("0700.HK", key, 4): .18, ("0700.HK", key, 14): .29,
              ("0700.HK", "27001/2025-01-01", 1): .5}  # same code, different listing
    table = flex._summary(sample, dates, quotes)
    assert len(table) == 9 and set(table.cost_bps) == {50, 150, 300}
    assert (table.n == 1).all() and (table.matched == 2).all() and (table.no_entry == 1).all()
    result = table[table.cost_bps == 150].set_index("policy")
    assert result.at["flex10", "stop"] == result.at["flex10", "early"] == 1
    assert result.at["flex10", "delay"] == 1 and result.at["fixed3", "delay"] == 0
    assert result.at["flex10", "mean_net"] == pytest.approx(base["net_150"])
    assert result.at["fixed10", "mean_exit_offset"] == 13
    assert result.at["fixed10", "win_rate"] == 1
    quotes.pop(("0700.HK", key, 14))
    late = flex._summary(sample, dates, quotes).query('policy == "fixed10"')
    assert (late.mean_net == -1).all() and (late.zero_recovery == 1).all()
    assert late.mean_exit_offset.isna().all()
    for field, bad in (("exit_day", dates[5]), ("net_50", 0.), ("net_150", .1), ("net_300", None)):
        changed = sample.copy()
        changed.loc[0, field] = bad
        with pytest.raises(ValueError, match="fixed-three"):
            flex._summary(changed, dates, quotes)
    with pytest.raises(ValueError, match="no complete"):
        flex._summary(pd.concat([sample, sample.iloc[[2]].assign(model="unfilled")]), dates, quotes)


def test_cohorts_must_include_each_ranked_stock_even_when_no_contract():
    dates = pd.Index(["2026-01-02", "2026-01-05"])
    keys = pd.DataFrame([("m", d, s) for d in dates for s in ["0700.HK", "0005.HK"]],
                        columns=["model", "day", "symbol"])
    events = keys.assign(status="no_contract", contract=None)
    events.loc[0, ["status", "contract"]] = ["no_entry", "12345/2025-11-05"]
    assert len(flex._cohorts({"m": 2}, dates, keys, events)) == 1
    with pytest.raises(ValueError, match="incomplete"):
        flex._cohorts({"m": 2}, dates, keys, events.iloc[:-1])
    with pytest.raises(ValueError, match="incomplete"):
        flex._cohorts({"m": 2}, dates, keys.iloc[:-1], events.iloc[:-1])
    events.loc[0, "contract"] = None
    with pytest.raises(ValueError, match="inconsistent"):
        flex._cohorts({"m": 2}, dates, keys, events)


def test_untraded_or_reused_contract_cannot_supply_marks(monkeypatch, tmp_path):
    dates = pd.Index(["2026-01-02", "2026-01-05", "2026-01-06", "2026-01-07"])
    contract = "19999/2025-09-01"
    frame = pd.DataFrame(dict(
        symbol="0700.HK", i=range(4), side=[1, 1, 1, -1], traded=[True, False, True, True],
        contract=[contract, contract, "19999/2026-01-06", contract], close=.21))
    manifest = {"sha256": "a", "missing_days": ""}
    monkeypatch.setattr(flex.hkex, "_month", lambda *args: (frame, manifest))
    inputs = pd.DataFrame([dict(symbol="0700.HK", contract=contract)])
    digests = {"2026-01": "a"}
    assert flex._quotes(tmp_path, inputs, digests, dates) == {("0700.HK", contract, 0): .21}
    frame.loc[0, "close"] = float("inf")
    with pytest.raises(ValueError, match="invalid HKEX close"):
        flex._quotes(tmp_path, inputs, digests, dates)
    manifest["missing_days"] = "2026-01-07"
    with pytest.raises(ValueError, match="incomplete HKEX archive"):
        flex._quotes(tmp_path, inputs, digests, dates)
    manifest.update(sha256="b", missing_days="")
    with pytest.raises(ValueError, match="changed"):
        flex._quotes(tmp_path, inputs, digests, dates)
