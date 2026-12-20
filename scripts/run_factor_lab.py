"""Reproduce the monthly research comparisons from the frozen local inputs."""
import hashlib
import pandas as pd

from scripts.prepare_factor_lab import ROOT, FRENCH
from quantit.research.factor_lab import experiment, french, annual, features, simulate, ff3_residual


def independent_tests(output):
    # Long-only sub-portfolios of the public value-weighted 5x5 grids.
    grid = french(ROOT/"25_Portfolios_BEME_OP_5x5.zip").loc["2000":"2026-10"]
    if grid.shape[1] != 25 or grid.columns[-1] != "HiBM HiOP" or grid.isna().any().any():
        raise ValueError("Unexpected B/M x OP monthly portfolio data")
    ff = french(ROOT/"F-F_Research_Data_5_Factors_2x3.zip").reindex(grid.index)
    checks = {"us_market": ff["Mkt-RF"]+ff.RF, "grid_equal":grid.mean(axis=1),
              "cheap":grid.iloc[:,15:].mean(axis=1),
              "profitable":grid.iloc[:,[i for i in range(25) if i%5>=3]].mean(axis=1),
              "cheap_profitable":grid.iloc[:,[18,19,23,24]].mean(axis=1)}
    sectors = french(ROOT/"49_Industry_Portfolios.zip").loc["1995":"2026-10"]
    x = features(sectors,{},sectors.notna())
    trade = pd.DataFrame(True,index=sectors.index,columns=sectors.columns)
    x["ff3"] = ff3_residual(sectors, french(ROOT/"F-F_Research_Data_5_Factors_2x3.zip"))
    for key in ["equal","mom","residual","ff3"]:
        score = x["mom" if key=="equal" else key].where(x["residual"].notna())
        run,_ = simulate(score,sectors.loc["2000":],trade,.001,broad=key=="equal")
        checks["industry_"+key] = run.net
    panel = pd.DataFrame(checks)
    panel.to_csv(output/"independent.csv",index_label="month")
    records = []
    for start,end in [("2000","2009"),("2010","2019"),("2020","2023"),("2024","2026"),("2026","2026")]:
        block = panel.loc[start:end]
        for name,r in block.items():
            wealth = (1+r).cumprod()
            records.append(dict(start=start,end=end,name=name,annual=annual(r),
                                cumulative=wealth.iloc[-1]-1,drawdown=(wealth/wealth.cummax().clip(lower=1)-1).min()))
    pd.DataFrame(records).to_csv(output/"independent_periods.csv",index=False)


def main():
    output = ROOT/"results"
    output.mkdir(exist_ok=True)
    independent_tests(output)
    summary, monthly = [], []
    for v in ["industry","cn","us","hk"]:
        a,b = experiment(ROOT,v)
        summary.append(a)
        monthly.append(b)
        print(v, b.index.min(), b.index.max(), flush=True)
        pd.concat(summary).to_csv(output/"summary.csv",index=False)
        pd.concat(monthly).to_csv(output/"monthly.csv",index_label="month")
    factors = []
    for v, names in [("US",FRENCH[1:3]),("APxJ", FRENCH[3:5])]:
        ff,mom = [french(ROOT/(name+".zip")) for name in names]
        panel = ff.join(mom.rename(columns={mom.columns[0]:"MOM"}),how="inner")
        for n in [12,36,60,120]:
            window = panel.loc[:"2026-10"].tail(n)
            for k in ["MOM","HML","RMW","CMA","SMB"]:
                factors.append(dict(region=v,months=n,end=window.index[-1],factor=k,
                                    annual_mean=12*window[k].mean(),positive=window[k].gt(0).mean()))
    pd.DataFrame(factors).to_csv(output/"factors.csv",index=False)
    with (output/"input.sha256").open("w") as f:
        for path in sorted(ROOT.iterdir()):
            if path.is_file():
                print(hashlib.sha256(path.read_bytes()).hexdigest(),path.name,sep="  ",file=f)


if __name__ == "__main__":
    main()
