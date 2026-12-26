"""Rank warrants for a fixed stock and direction. No directional stock selection."""
from hashlib import sha256
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge

PLAN = Path(__file__).resolve().parents[3] / "research/hk-matrix/PRICING_PLAN.md"
PLAN_SHA = "c48a2963b11cde3ac240a2df0072f73a0f6e96561205a348621f106439cbd9c5"
KEY = ["day", "symbol", "side"]
SCENARIOS = ("net_50", "net_150", "net_300", "extreme_150")
SPLITS = {
    "train": ("2026-01-01", "2026-06-30"),
    "validation": ("2026-07-01", "2026-09-30"),
    "review": ("2026-10-01", "2026-12-11"),
}


def _sample(candidates, calendar, members):
    """No group is included unless its *latest* possible exit is in the same split."""
    groups = candidates[candidates.qualified >= 2].copy()
    col = members.columns.get_indexer(groups.symbol)
    row = members.index.get_indexer(groups.day.str[:7])
    if (col < 0).any() or (row < 0).any():
        raise ValueError("incomplete warrant membership")
    groups = groups[members.to_numpy()[row, col] == 1].copy()
    groups["split"] = None
    for label, (lo, hi) in SPLITS.items():
        ix = np.flatnonzero((calendar >= lo) & (calendar <= hi))
        if len(ix) > 7:
            groups.loc[groups.i.between(ix[0], ix[-1] - 7), "split"] = label
    return groups.dropna(subset=["split"]).sort_values(
        KEY + ["turnover", "contract"], ascending=[True, True, True, False, True]
    ).reset_index(drop=True)


def _aligned(quotes, group, offset):
    """Lookup exact sessions, never the next available row or a reused instrument."""
    key = pd.MultiIndex.from_arrays([group.contract, group.i + offset])
    return quotes.reindex(key).set_axis(group.index)


def _rank(values, g):
    # Average rank of a tied set is centered. Missing data contribute zero.
    parts = values.replace([np.inf, -np.inf], np.nan).groupby([g[k] for k in KEY])
    n = parts.transform("count")
    return ((parts.rank() - (n + 1) / 2) / n).fillna(0.)


def _design(g, quotes, close):
    prev = [_aligned(quotes, g, -k) for k in range(1, 5)]
    history = pd.concat([g.close] + [x.close for x in prev], axis=1, ignore_index=True)
    history = history.where(history > 0)
    daily = history.iloc[:, :-1].to_numpy() / history.iloc[:, 1:].to_numpy() - 1
    price = pd.DataFrame(dict(
        price=g.close, value=g.turnover, median=g.median5, surge=g.turnover / g.median5,
        ret1=daily[:, 0], ret4=g.close / history[4] - 1, volatility=daily.std(axis=1),
        width=(g.high - g.low) / g.close, vwap_gap=g.close * g.volume / g.turnover - 1,
    ))
    terms = pd.DataFrame(dict(
        tenor=g.dte, age=(pd.to_datetime(g.day) - pd.to_datetime(g.listed)).dt.days,
        strike_side=g.strike * g.side, entitlement=g.ratio, package=g.close * g.ratio,
    ))
    iv = pd.DataFrame(dict(
        iv=prev[0].iv_pct, delta=prev[0].delta_pct.abs(),
        scaled_delta=prev[0].delta_pct.abs() * prev[0].ratio,
        iv_change=prev[0].iv_pct - prev[1].iv_pct, missing_iv=prev[0].iv_pct.isna().astype(float),
    ))
    x = _rank(pd.concat([price, terms, iv], axis=1), g)
    days = close.index.get_indexer(pd.to_datetime(g.day))
    names = close.columns.get_indexer(g.symbol)
    if (days < 0).any() or (names < 0).any():
        raise ValueError("missing stock history for pricing")
    momentum = close.pct_change(5, fill_method=None).to_numpy()[days, names] * g.side
    vol = close.pct_change(fill_method=None).rolling(20).std().to_numpy()[days, names] * np.sqrt(252)
    for k in ("price", "strike_side", "tenor"):
        x[k + "_mom"] = x[k] * momentum
        x[k + "_vol"] = x[k] * vol
    scopes = dict(price=list(price), terms=[k for k in x if k not in iv], iv=list(x))
    return x.replace([np.inf, -np.inf], np.nan).fillna(0.), scopes, iv.iv


def _outcomes(g, quotes, dates):
    """Cash return on failed entry. Three extra sessions or zero on failed exit."""
    entry = _aligned(quotes, g, 1)
    bought = entry.traded.eq(True) & (entry.close > 0)
    result = pd.DataFrame(index=g.index)
    result["status"] = np.where(bought, "zero_recovery", "cash")
    result["entry_day"] = pd.Series(dates.take(g.i + 1), index=g.index).where(bought)
    result["exit_day"] = pd.Series(None, index=g.index, dtype=object)
    result["entry_px"] = entry.close.where(bought)
    result["exit_px"] = np.where(bought, 0., np.nan)
    result["entry_outside"] = bought & entry.outside.eq(True)
    result["exit_outside"] = False
    extreme_entry = entry[["close", "high"]].max(axis=1).where(bought)
    extreme_exit = result.exit_px.copy()
    for offset in range(4, 8):
        sell = _aligned(quotes, g, offset)
        good = result.status.eq("zero_recovery") & sell.traded.eq(True) & (sell.close > 0)
        result.loc[good, "status"] = "closed" if offset == 4 else "delayed"
        result.loc[good, "exit_day"] = dates.take(g.i[good] + offset)
        result.loc[good, "exit_px"] = sell.close[good]
        result.loc[good, "exit_outside"] = sell.outside.eq(True)[good]
        extreme_exit.loc[good] = sell[["low", "close"]].min(axis=1)[good]
    for bps in (50, 150, 300):
        result[f"net_{bps}"] = (result.exit_px / result.entry_px * (10000-bps) / (10000+bps) - 1).where(bought, 0.)
    result["extreme_150"] = (extreme_exit / extreme_entry * 9850 / 10150 - 1).where(bought, 0.)
    return result


def _fit(g, x, scopes, train):
    samples = g.loc[train.index]
    y = _rank(train[["net_150"]], samples).net_150
    weights = 1. / samples.qualified
    estimators, features = {}, []
    for scope, cols in scopes.items():
        ridge = Ridge(alpha=20)
        tree = HistGradientBoostingRegressor(max_iter=40, learning_rate=.05, max_leaf_nodes=7,
                                             min_samples_leaf=60, early_stopping=False,
                                             random_state=20261226)
        for name, estimator in [("ridge", ridge), ("tree", tree)]:
            estimator.fit(x.loc[train.index, cols], y, sample_weight=weights)
            estimators[name + "_" + scope] = (estimator, cols)
        features.extend(dict(scope=scope, feature=k, ridge_coef=v) for k, v in zip(cols, ridge.coef_))
    return estimators, pd.DataFrame(features)


def _picks(g, x, estimators, outcomes):
    # Original order breaks ties by turnover and contract identifier.
    cols = KEY + ["split", "contract", "qualified", "turnover", "lag_iv_pct"]
    candidates = g.loc[outcomes.index, cols].join(outcomes)
    baseline = candidates.drop_duplicates(KEY)
    base = baseline[KEY + ["contract", *SCENARIOS]].rename(
        columns={k: "base_" + k for k in ["contract", *SCENARIOS]})
    picks = [baseline.assign(model="active")]
    for name, (estimator, features) in estimators.items():
        score = estimator.predict(x.loc[outcomes.index, features])
        ranked = candidates.assign(score=score)
        ids = ranked.groupby(KEY).score.idxmax()
        picks.append(ranked.loc[ids].assign(model=name))
    events = pd.concat(picks, ignore_index=True).merge(base, on=KEY, validate="m:1")
    events["different"] = events.contract != events.base_contract
    return events


def _summary(events, monthly=False):
    keys = ["split", "model", "side"] + (["month"] if monthly else [])
    both = pd.concat([events, events.assign(side=0)], ignore_index=True)
    both = both.assign(month=both.day.str[:7], no_entry=both.status == "cash",
                       delayed=both.status == "delayed", zero=both.status == "zero_recovery")
    common = both.groupby(keys).agg(
        groups=("day", "size"), days=("day", "nunique"), symbols=("symbol", "nunique"),
        distinct_picks=("different", "sum"), no_entry=("no_entry", "sum"),
        delayed=("delayed", "sum"), zero_recovery=("zero", "sum"),
        entry_outside=("entry_outside", "sum"), exit_outside=("exit_outside", "sum"),
    )
    tables = []
    for scenario in SCENARIOS:
        frame = both.assign(net=both[scenario], active=both["base_" + scenario])
        groups = frame.assign(diff=frame.net - frame.active).groupby(keys)
        stats = groups.agg(mean_net=("net", "mean"), mean_active=("active", "mean"),
                           mean_delta=("diff", "mean"), median_delta=("diff", "median"))
        stats["without_best"] = ((groups["diff"].sum() - groups["diff"].max())
                                 / (common.groups - 1).where(common.groups > 1))
        tables.append(common.join(stats).assign(scenario=scenario))
    return pd.concat(tables).reset_index()


def _freeze(validation):
    scores = validation[(validation.split == "validation") & (validation.side == 0)
                        & (validation.scenario == "net_150") & (validation.model != "active")]
    return scores.sort_values(["mean_delta", "model"], ascending=[False, True]).iloc[0]


def run(root, pool, candidates, close, calendar):
    if sha256(PLAN.read_bytes()).hexdigest() != PLAN_SHA:
        raise ValueError("PRICING_PLAN.md digest changed")
    members = pd.read_csv(Path(root) / "research/factor_lab/validation/hk_expanded/members.csv", index_col=0)
    g = _sample(candidates, calendar, members)
    if set(g.split) != set(SPLITS):
        raise ValueError("incomplete pricing splits")
    cols = ["contract", "i", "traded", "close", "high", "low", "outside", "iv_pct", "delta_pct", "ratio"]
    quotes = pool.loc[pool.contract.isin(g.contract), cols].set_index(["contract", "i"], verify_integrity=True)
    dates = calendar.strftime("%Y-%m-%d")
    x, scopes, g["lag_iv_pct"] = _design(g, quotes, close)
    train = _outcomes(g[g.split == "train"], quotes, dates)
    estimators, features = _fit(g, x, scopes, train)
    validation = _outcomes(g[g.split == "validation"], quotes, dates)
    validation_picks = _picks(g, x, estimators, validation)
    frozen = _freeze(_summary(validation_picks))
    review = _outcomes(g[g.split == "review"], quotes, dates)
    review_picks = _picks(g, x, estimators, review)
    events = pd.concat([validation_picks, review_picks], ignore_index=True)
    summary = _summary(events)
    selected = summary[(summary.side == 0) & (summary.split == "review") &
                       (summary.model == frozen.model)].set_index("scenario")
    checks = selected.loc[["net_150", "net_300", "extreme_150"], ["mean_net", "mean_delta"]]
    passed = bool(frozen.mean_net > 0 and frozen.mean_delta > 0 and (checks > 0).all().all()
                  and selected.at["net_150", "without_best"] > 0)
    decisions = []
    for split, frame in g.groupby("split", sort=False):
        decisions.append(dict(split=split, contracts=len(frame), groups=len(frame.drop_duplicates(KEY)),
                              lag_iv_observed=int(frame.lag_iv_pct.notna().sum()),
                              first_signal=frame.day.min(), last_signal=frame.day.max(),
                              latest_allowed_exit=dates[frame.i.max() + 7], frozen=frozen.model,
                              passed=passed, plan_sha256=PLAN_SHA))
    raw = g[KEY + ["contract", "split", "qualified", "lag_iv_pct", "turnover"]]
    audit = raw.join(x.add_prefix("x_")).join(pd.concat([train, validation, review]))
    return dict(pricing_candidates=audit, pricing_features=features, pricing_events=events,
                pricing_summary=summary, pricing_monthly=_summary(events, True),
                pricing_decision=pd.DataFrame(decisions))
