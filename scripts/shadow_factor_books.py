"""Freeze monthly model portfolios. No brokerage, simulated orders or ledger access."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile

import pandas as pd

from quantit.research.factor_lab import COST, features, local_panel, simulate, weights
from scripts.prepare_factor_lab import ROOT

INITIAL = pd.Period("2026-12", freq="M")
BOOKS = [
    ("shadow-us-blue", "us", "美股蓝筹 · 12−1 动量", "mom", "2024"),
    ("shadow-us-residual", "us", "美股大池 · 残差动量", "residual", "2020"),
    ("shadow-hk-balanced", "hk", "港股大池 · 动量与低波动", "balanced", "2020"),
]


def continuous(score, returns, flags, cost, broad=False):
    """Keep the final month's portfolio open; remove only the end-of-study exit."""
    perf, allocation = simulate(score, returns, flags, cost, broad=broad)
    row = perf.iloc[-1]
    ending = allocation.iloc[-1]*(1+returns.iloc[-1].fillna(0))/(1+row.gross)
    traded = max(0., row.turnover-ending.sum())
    perf.loc[perf.index[-1], ["turnover","net","stress"]] = [
        traded, (1+row.gross)*(1-cost*traded)-1, (1+row.gross)*(1-2*cost*traded)-1]
    return perf, ending


def pick(score, old, observed):
    """Produce opening target weights only, without using the holding month's return."""
    if observed.mean() < .80 or not observed[old.gt(0)].all():
        raise ValueError("Incomplete opening data or missing prior holding; cannot infer a fill")
    target = weights(score, old, observed)
    if not math.isclose(float(target.sum()),1.,abs_tol=1e-8) or (target<0).any():
        raise ValueError("Invalid portfolio weights")
    return target


def freeze(path, month, decisions):
    """Append the entire three-book cohort atomically and reject revised decisions."""
    raw = json.dumps(decisions,sort_keys=True,ensure_ascii=False,allow_nan=False)
    when = datetime.now(timezone.utc).isoformat()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS decisions(
            month TEXT PRIMARY KEY, recorded_at TEXT NOT NULL, payload TEXT NOT NULL)""")
        db.execute("BEGIN IMMEDIATE")
        prior = db.execute("SELECT recorded_at,payload FROM decisions WHERE month=?",(str(month),)).fetchone()
        if prior:
            if prior[1] != raw:
                raise ValueError("The frozen month differs; never overwrite a historical decision")
            return prior[0]
        if month != INITIAL and not db.execute("SELECT 1 FROM decisions WHERE month=?",
                                               (str(month-1),)).fetchone():
            raise ValueError("Missing previous monthly decision")
        db.execute("INSERT INTO decisions VALUES (?,?,?)",(str(month),when,raw))
    return when


def previous(path, month):
    with closing(sqlite3.connect(path)) as db:
        row = db.execute("SELECT payload FROM decisions WHERE month=?", (str(month),)).fetchone()
    if not row:
        raise ValueError("Previous decision not found")
    return json.loads(row[0])


def build(root, month, log):
    now = pd.Timestamp.now(tz="Asia/Shanghai").tz_localize(None).to_period("M")
    if month < INITIAL or month > now:
        raise ValueError("Invalid shadow month")
    prior = previous(log,month-1) if month > INITIAL else {}
    chips = json.loads((Path(__file__).resolve().parents[1]/"quantit/api/blue_chips.json").read_text())
    blue = [r["symbol"] for r in chips if r["market"]=="us"]
    result, decisions = [], {}
    for venue in ("us","hk"):
        ret,extra,mask,y,flags,observed = local_panel(root,venue)
        if month not in ret.index:
            raise ValueError("Refresh monthly prices before recording a decision")
        x = features(ret,extra,mask)
        for ident,v,name,method,start in BOOKS:
            if v != venue:
                continue
            names = blue if method=="mom" else list(y.columns)
            required = ["mom","residual","lowvol"] if method=="mom" else list(x)
            common = pd.concat([x[key].notna() for key in required]).groupby(level=0).all()
            raw = x[method] if method!="balanced" else x["mom"]+x["residual"]+x["lowvol"]
            score = raw.where(common).loc[:,names]
            returns = y.loc[start:,names]
            perf, old = continuous(score,returns,flags[names],COST[v])
            base,_ = continuous(score,returns,flags[names],COST[v],broad=True)
            if prior:
                held = prior[ident]["holdings"]
                old = pd.Series({("SQ" if r["symbol"]=="XYZ" else r["symbol"]):r["weight"] for r in held})
                if not old.index.isin(names).all():
                    raise ValueError("Missing previous symbol")
                old = old.reindex(names,fill_value=0.)
            else:
                # US performance ends in October. Only carry membership across November.
                for t in pd.period_range(returns.index[-1]+1,month-1,freq="M"):
                    old = pick(score.loc[t],old,observed.loc[t,names])
            # ROKU was acquired in November. The membership-only bridge omits
            # this extinguished security, without booking a disposal or recovery.
            if month == INITIAL and "ROKU" in old.index:
                old["ROKU"] = 0.
            target = pick(score.loc[month],old,observed.loc[month,names])
            holdings = [dict(symbol="XYZ" if s=="SQ" else s,weight=float(w))
                        for s,w in target.items() if w>0]
            decisions[ident] = dict(holdings=holdings,signalMonth=str(month-1),
                                    asof=str(month),kind="research_target")
            series = [dict(date=str(t),net=row.net,stress=row.stress,base=base.at[t,"net"],
                           stressBase=base.at[t,"stress"],turnover=row.turnover)
                      for t,row in perf.iterrows()]
            result.append(dict(id=ident,name=name,venue=v,source="月度独立影子组合 · 历史回放",
                               description=f"按 {month-1} 月末信息，取前 20% 等权，前 35% 保留。"
                                           f"回放截至 {returns.index[-1]}，末月不强制卖出。",
                               advice="目标权重仅供观察。首次建档发生在十二月中，历史曲线不属于前瞻业绩。",
                               series=series, **decisions[ident]))
    recorded = freeze(log,month,decisions)
    return dict(strategies=result,notes=[
        f"影子目标记录于 {recorded}，不向账户下单。首期 2026-12 为事后重建，未将回放记作前瞻收益。",
        "美股回放停在 2026-10，11 月只延续入选名单，12 月剔除已被收购的 ROKU，不假定结算价格。目标权重未扣费，历史收益计入交易成本。"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--month",default=str(INITIAL))
    parser.add_argument("--root",type=Path,default=ROOT)
    args = parser.parse_args()
    output = ROOT/"results"
    output.mkdir(exist_ok=True)
    report = build(args.root,pd.Period(args.month,freq="M"),ROOT/"shadow_decisions.sqlite3")
    with NamedTemporaryFile("w",dir=output,encoding="utf8",delete=False) as f:
        json.dump(report,f,ensure_ascii=False,allow_nan=False)
    Path(f.name).replace(output/"shadow.json")
    print([(b["id"],b["asof"],len(b["holdings"])) for b in report["strategies"]])


if __name__ == "__main__":
    main()
