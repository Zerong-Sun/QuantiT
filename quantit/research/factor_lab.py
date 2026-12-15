"""Monthly long-only factor comparisons. All timestamps denote the return month."""
from __future__ import annotations

import json
import re
import zipfile

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from sklearn.linear_model import Ridge

from quantit.research.us_returns import adjusted

COST = {"us": .001, "hk": .0025, "cn": .002, "industry": .001}
FIRST = 2020


def french(path):
    """Read just the first monthly return block (industry file contains multiple tables)."""
    with zipfile.ZipFile(path) as z:
        lines = z.read(z.namelist()[0]).decode("latin1").splitlines()
    start = next(i for i,x in enumerate(lines) if re.match(r"^\d{6}\s*,", x))
    cols = [s.strip() for s in lines[start-1].split(",")[1:]]
    rows = {}
    for line in lines[start:]:
        if not re.match(r"^\d{6}\s*,", line):
            break
        rows[pd.Period(line[:6], freq="M")] = [float(v) for v in line.split(",")[1:]]
    return pd.DataFrame.from_dict(rows, orient="index", columns=cols).replace([-99.99,-999],np.nan)/100


def local_panel(root, venue):
    records = json.loads((root/"manifest.json").read_text())
    data = {r["symbol"]:pd.read_parquet(root/f"{venue}_{r['symbol']}.parquet")
            for r in records if r["venue"] == venue and "error" not in r}
    if venue == "us" and "SQ" in data:
        old, new = data["SQ"].loc[:"2025-01-17"], pd.read_parquet(root/"block_XYZ.parquet")
        if old.index[-1] != pd.Timestamp("2025-01-17") or new.index[0] != pd.Timestamp("2025-01-21"):
            raise ValueError("Check Block symbol history")
        data["SQ"] = pd.concat([old,new],verify_integrity=True)
    if venue == "us":
        data = {s:adjusted(root,s,f) for s,f in data.items()}
    c, op, vol = [pd.concat({s:f[k] for s,f in data.items()},axis=1).sort_index()
                  for k in ("close","open","volume")]
    months = c.index.to_period("M")
    first, last = ~months.duplicated(), ~months.duplicated(keep="last")
    def monthly(x, mask):
        out = x.loc[mask].copy()
        out.index = out.index.to_period("M")
        return out
    # No backfill, including for a new listing or an untradeable month.
    close = monthly(c, last)
    mret = close.pct_change(fill_method=None)
    daily = c.pct_change(fill_method=None)
    recent = {
        "rev5": -monthly(c.pct_change(5,fill_method=None),last),
        "intraday": monthly(np.log(c/op).rolling(63,min_periods=55).sum(),last),
        "overnight": monthly(np.log(op/c.shift()).rolling(63,min_periods=55).sum(),last),
        "quiet": -monthly(daily.rolling(63,min_periods=55).std(),last),
        "volume": monthly(vol.rolling(20).mean()/vol.rolling(120,min_periods=100).mean(),last),
        "high": monthly(c/c.rolling(252,min_periods=210).max(),last),
    }
    tradable = (op.notna() & (vol>0))
    if venue == "cn":
        # Conservative proxy for a blocked limit open; ST and IPO exceptions not modeled.
        limit = pd.Series([.195 if s.startswith(("30","68")) else .095 for s in c],index=c.columns)
        tradable &= (op/c.shift()-1).abs().lt(limit,axis=1)
    executable = monthly(tradable,first)
    # Value suspended positions at last available close, never trade on this proxy.
    price = monthly(op.combine_first(c.ffill().shift()),first)
    returns = price.shift(-1)/price-1
    price_filter = pd.concat({s:f.raw_close for s,f in data.items()},axis=1) if venue=="us" else c
    eligible = (price_filter >= (10 if venue=="us" else 1)) & (vol>0) & (daily.abs().rolling(126,min_periods=110).max()<.5)
    mask = monthly(eligible,last)
    # Do not assume an acquisition payout for ROKU in November.
    end = "2026-10" if venue == "us" else "2026-11"
    return mret, recent, mask, returns.iloc[:-1].loc[:end], executable, monthly(op.notna(),first)


def features(ret, extra, eligible):
    """Construct month t features from information through month t-1 only."""
    market = ret.mean(axis=1)
    beta = ret.rolling(24,min_periods=18).cov(market)/market.rolling(24,min_periods=18).var().values[:,None]
    resid = ret - beta.mul(market,axis=0)
    x = {"mom": (1+ret.shift()).rolling(11).apply(np.prod,raw=True)-1,
         "mom6": (1+ret.shift()).rolling(5).apply(np.prod,raw=True)-1,
         "lowvol": -ret.rolling(12).std(), "beta": -beta,
         "residual": resid.shift().rolling(6).mean()/resid.shift().rolling(6).std(),
         "rev1": -ret, "max": -ret.rolling(12).max(),
         "breadth": ret.gt(0).rolling(12).sum(), **extra}
    out = {}
    for key, values in x.items():
        v = values.where(eligible).replace([np.inf,-np.inf],np.nan)
        out[key] = (v.rank(axis=1,pct=True)-.5).shift()
    return out


def ff3_residual(returns, factors):
    """US industry robustness variant. Leave one full month for factor availability."""
    ff = factors.reindex(returns.index)
    y = returns.sub(ff.RF,axis=0)
    design = ff[["Mkt-RF","SMB","HML"]].assign(intercept=1.)
    out = pd.DataFrame(np.nan, index=y.index, columns=y.columns)
    for i in range(37,len(y)):
        x = design.iloc[i-37:i-1].to_numpy()
        block = y.iloc[i-37:i-1].dropna(axis=1)
        if not np.isfinite(x).all() or not len(block.columns):
            continue
        b = np.linalg.lstsq(x,block.to_numpy(),rcond=None)[0]
        residual = (block.to_numpy()-x@b)[-11:]
        std = residual.std(axis=0)
        out.loc[y.index[i],block.columns] = residual.mean(axis=0)/np.where(std>1e-10,std,np.nan)
    return out


def forecasts(x, y, first=FIRST):
    # Rank labels suppress sensitivity to price scale and return outliers.
    X = pd.concat({k:v.stack(future_stack=True) for k,v in x.items()},axis=1).dropna()
    X = X.loc[X.index.get_level_values(0).isin(y.index)]
    targets = y.stack(future_stack=True).reindex(X.index)
    targets = targets.groupby(level=0).rank(pct=True)-.5
    dates = X.index.get_level_values(0)
    result = {k:pd.Series(np.nan,index=X.index) for k in ("ridge","tree")}
    for year in range(first, y.index[-1].year+1):
        # Exclude December: its exit at January open is not known in December.
        train = (dates < pd.Period(f"{year-1}-12",freq="M")) & (dates.year >= year-10) & targets.notna()
        test = dates.year == year
        if not test.any() or train.sum()<250:
            raise ValueError(f"not enough samples for {year}")
        for name, model in [
            ("ridge",Ridge(alpha=80)),
            ("tree",LGBMRegressor(n_estimators=80,num_leaves=7,learning_rate=.04,
                                   min_child_samples=80,reg_lambda=5,random_state=42,
                                   n_jobs=2,verbosity=-1,deterministic=True,force_col_wise=True))]:
            model.fit(X.loc[train],targets.loc[train])
            result[name].loc[test] = model.predict(X.loc[test])
    scores = {k:v.unstack().reindex_like(y) for k,v in result.items()}
    scores["blend"] = sum(v.rank(axis=1,pct=True) for v in scores.values())/2
    return scores


def weights(score, old, can_trade, broad=False, buffer=True, *, all_tradable=False):
    """Equal weight, top quintile; incumbents retained inside top 35%."""
    frozen = (~can_trade) & old.gt(0)
    target = old.where(frozen,0.)
    ranked = score.dropna().sort_values(ascending=False,kind="stable")
    n = len(ranked) if broad else max(5, int(np.ceil(.2*len(ranked))))
    if len(ranked)<15:
        raise ValueError("insufficient cross-section")
    keep = ranked.head(int(np.ceil(.35*len(ranked)))).index if buffer and not broad else []
    kept = [s for s in keep if old[s]>0 and can_trade[s]]
    names = (kept+[s for s in ranked.index if s not in kept and can_trade[s]])[:max(0,n-int(frozen.sum()))]
    if broad and all_tradable:
        # Out-of-universe frozen names consume cash but never displace an eligible name.
        names = list(score.index[score.notna() & can_trade])
    if names:
        target.loc[names] = max(0,1-target.sum())/len(names)
    return target


def simulate(score,y,tradable,cost,broad=False,buffer=True, *, hold_if_sparse=False, all_tradable=False):
    old = pd.Series(0.,index=y.columns)
    records, holdings = [], []
    for t in y.index:
        if hold_if_sparse and score.loc[t].count() < 15:
            # Drift existing holdings without trading through reporting gaps.
            w = old.copy()
        else:
            w = weights(score.loc[t],old,tradable.loc[t],broad,buffer,all_tradable=all_tradable)
        r = y.loc[t]
        if r[w>0].isna().any():
            raise ValueError(f"unpriced holding at {t}")
        turnover = (w-old).abs().sum()
        gross = (w*r).sum()
        end = w*(1+r.fillna(0))
        if t == y.index[-1]:
            turnover += end.sum()/(1+gross)
        old = end/(1+gross)
        records.append((gross,turnover,(1+gross)*(1-turnover*cost)-1,
                        (1+gross)*(1-2*turnover*cost)-1))
        holdings.append(w)
    return pd.DataFrame(records,index=y.index,columns=["gross","turnover","net","stress"]),pd.DataFrame(holdings,index=y.index)


def annual(r):
    return (1+r).prod()**(12/len(r))-1


def metrics(ret, base):
    wealth = (1+ret.net).cumprod()
    active = ret.net-base.net
    # Moving blocks retain some serial dependence. Descriptive, no multiplicity correction.
    rng = np.random.default_rng(20261215)
    n = len(active)
    starts = rng.integers(n,size=(2000,(n+5)//6))
    idx = ((starts[:,:,None]+np.arange(6))%n).reshape(2000,-1)[:,:n]
    ci = np.quantile(active.to_numpy()[idx].mean(axis=1)*12,[.025,.975])
    return dict(months=n, net=annual(ret.net), excess=annual(ret.net)-annual(base.net),
                stress_excess=annual(ret.stress)-annual(base.stress),
                drawdown=(wealth/wealth.cummax().clip(lower=1)-1).min(),
                turnover=ret.turnover.mean(), active_lo=ci[0],active_hi=ci[1],
                recent=(1+ret.net.iloc[-12:]).prod()-(1+base.net.iloc[-12:]).prod())


def experiment(root,venue):
    if venue=="industry":
        y = french(root/"49_Industry_Portfolios.zip").loc["1998-01":"2026-10"]
        # The industry return is theoretical. No constituent replication costs.
        x = features(y,{},y.notna())
        tradable = pd.DataFrame(True,index=y.index,columns=y.columns)
    else:
        r,extra,mask,y,tradable,observed = local_panel(root,venue)
        x = features(r,extra,mask)
    models = forecasts(x,y)
    common = models["ridge"].notna()
    scores = {"equal": x["mom"], "mom":x["mom"], "residual":x["residual"],
              "defensive": x["lowvol"]+x["beta"], "reversal":x["rev1"],
              "balanced":x["mom"]+x["residual"]+x["lowvol"], **models,
              "tree_no_buffer":models["tree"]}
    if venue=="industry":
        scores["ff3"] = ff3_residual(y,french(root/"F-F_Research_Data_5_Factors_2x3.zip"))
    y = y.loc[str(FIRST):]
    runs, delayed, rows = {}, {}, []
    for name, score in scores.items():
        score = score.reindex_like(y).where(common)
        ret,w = simulate(score,y,tradable,COST[venue],name=="equal",name!="tree_no_buffer")
        runs[name] = ret
        delayed[name], _ = simulate(score.shift(), y.iloc[1:], tradable, COST[venue],
                                    name=="equal",buffer=name!="tree_no_buffer")
        if venue!="industry":
            ret["proxy_marks"] = ((w>0)&~observed.shift(-1,fill_value=False).loc[y.index]).sum(axis=1)
        ret["eligible"] = score.count(axis=1)
        ret["rank_ic"] = score.corrwith(y.where(score.notna()),axis=1,method="spearman") if name!="equal" else np.nan
        ret["name"] = name
        ret["venue"] = venue
        for label,start,end in [("all","2020","2026"),("early","2020","2023"),("late","2024","2026")]:
            part = ret.loc[start:end]
            active = part.net-runs["equal"].net.loc[start:end]
            trim = active.nlargest(3).index
            rows.append(dict(venue=venue,name=name,period=label,ic=part.rank_ic.mean(),
                             delayed_excess=annual(delayed[name].net.loc[start:end])-annual(delayed["equal"].net.loc[start:end]),
                             trimmed_excess=annual(part.net.drop(trim))-annual(runs["equal"].net.loc[start:end].drop(trim)),
                             **metrics(part,runs["equal"].loc[start:end])))
    return pd.DataFrame(rows),pd.concat(runs.values())
