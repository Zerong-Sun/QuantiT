"""Independent investability check. Sector ETFs are not French industry portfolios."""
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from quantit.data.daily_store import clean, sina
from quantit.research.factor_lab import features, ff3_residual, french, annual
from scripts.prepare_factor_lab import ROOT
from quantit.research.us_returns import adjusted, download_actions

SECTORS = "XLB XLC XLE XLF XLI XLK XLP XLRE XLU XLV XLY".split()


def load(s):
    file = ROOT / f"sector_{s}.parquet"
    if not file.exists():
        clean(sina("us",s),"us").loc["2013":"2026-12-14"].to_parquet(file)
    download_actions(ROOT,s)
    return adjusted(ROOT,s,pd.read_parquet(file))


def portfolio(scores, returns, n=3):
    old = pd.Series(0.,index=returns.columns)
    out = []
    for date,r in returns.iterrows():
        ranking = scores.loc[date].dropna().sort_values(ascending=False).index
        if len(ranking)<8:
            raise ValueError(f"Too few industries in {date}")
        hold = [s for s in ranking[:4] if old[s]>0] if n else []
        pick = (hold+[s for s in ranking if s not in hold])[:n] if n else ranking
        w = old*0.
        w.loc[pick] = 1/len(pick)
        turnover = (w-old).abs().sum()+int(date==returns.index[-1])
        gross = (w*r).sum()
        old = w*(1+r)/(1+gross)
        out.append([date, (1+gross)*(1-turnover*.001)-1, (1+gross)*(1-turnover*.002)-1, turnover])
    return pd.DataFrame(out, columns=["month","net","stress","turnover"]).set_index("month")


def main():
    with ThreadPoolExecutor(2) as pool:
        frames = dict(zip(SECTORS+["SPY"],pool.map(load, SECTORS+["SPY"])))
    c,op = [pd.concat({k:f[key] for k,f in frames.items()},axis=1).sort_index() for key in ["close","open"]]
    m = c.index.to_period("M")
    closes = c.loc[~m.duplicated(keep="last")].set_axis(m.unique())
    opens = op.loc[~m.duplicated()].set_axis(m.unique())
    r = closes[SECTORS].pct_change(fill_method=None)
    raw = opens.shift(-1)/opens-1
    y = raw.loc["2020":"2026-11"]
    if y.isna().any().any() or len(y)!=83:
        raise ValueError(y.isna().sum())
    print("Worst daily move",c.loc["2017":].pct_change(fill_method=None).abs().max().round(3).to_dict())
    x = features(r,{},r.notna())
    x["ff3"] = ff3_residual(r,french(ROOT/"F-F_Research_Data_5_Factors_2x3.zip"))
    outputs = []
    for name in ["equal","mom","residual","ff3","balanced","SPY"]:
        if name=="SPY":
            ret = pd.DataFrame({"net":y.SPY,"stress":y.SPY,"turnover":0.})
            ret.loc[[ret.index[0],ret.index[-1]],"turnover"] = 1.
            for col,cost in [("net",.001),("stress",.002)]:
                ret[col] = (1+ret[col])*(1-cost*ret.turnover)-1
        else:
            score = x["mom"] if name=="equal" else x["mom"]+x["lowvol"]+x["residual"] if name=="balanced" else x[name]
            ret = portfolio(score.where(x["ff3"].notna() & x["residual"].notna()),y[SECTORS],0 if name=="equal" else 3)
        ret["strategy"] = name
        outputs.append(ret)
        print(name, [round(100*annual(ret.net.loc[a:b]),2) for a,b in [("2020","2023"),("2024","2026"),("2020","2026")]],
              round(100*((1+ret.net.loc["2026"]).prod()-1),2))
    pd.concat(outputs).to_csv(ROOT/"results/sector_etfs.csv",index_label="month")


if __name__ == "__main__":
    main()
