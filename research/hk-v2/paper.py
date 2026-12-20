"""Forward-only V2 book. The extra row previews next-open decisions, never fills."""
import json
import pandas as pd
import lab

ROOT = lab.ROOT
START = pd.Timestamp("2026-12-17")
CFG = lab.Params(**json.loads((ROOT / "paper.json").read_text())["params"])
REASONS = dict(regime="市场过滤", stop="ATR止损", take="ATR止盈", trend="趋势退出", time="到期")


def panel(raw, dividend):
    seed = pd.read_csv(ROOT / "seed.csv", header=[0, 1], index_col=0, parse_dates=True)
    dates = pd.DatetimeIndex([r[0] for r in raw["HSI"] if r[0] >= str(START.date())])
    codes = list(seed["open"])
    frames = {}
    for t in codes + ["HSI"]:
        rows = [r[:6] + [dividend(r[6]) if len(r)>6 else 0] for r in raw[t] if r[0] >= str(START.date())]
        f = pd.DataFrame(rows, columns="date open close high low volume div".split()).set_index("date").astype(float)
        f.index = pd.to_datetime(f.index)
        frames[t] = f.reindex(dates)
    idx = pd.concat([seed["close"]["HSI"], frames.pop("HSI").close]).to_frame("close")
    def field(key):
        return pd.DataFrame({t:f[key] for t,f in frames.items()})
    spot = pd.concat([seed["close"][codes], field("close")])
    # Preserve past fills across ex-dates using a forward total-return series.
    scale = (1 - field("div") / spot.ffill().shift().loc[dates]).fillna(1).cumprod().rdiv(1)
    fields = [pd.concat([seed[k][codes], field(k) * scale]) for k in ("open","close","high","low")]
    fields.append(pd.concat([seed["volume"], field("volume")]))
    roster = pd.read_csv(ROOT / "members.csv", index_col=0)
    roster.columns = ["0"+t[:4] for t in roster]
    months = idx.index.strftime("%Y-%m")
    mem = roster.reindex(months, method="ffill").fillna(0).set_axis(idx.index)[codes].eq(1)
    # A copy of the last close as hypothetical next open. Only the preceding
    # row can generate signals in lab.run. Never publish this row as history.
    for f in [*fields, mem, idx, spot]:
        f.loc[dates[-1]+pd.Timedelta(days=1)] = f.iloc[-1]
    weights = pd.read_csv(ROOT / "paper_weights.csv", index_col=0)
    p = lab.Panel((*fields,mem,idx),weights,spot)
    return p, scale, roster.index[-1]


def snapshot(raw, dividend, names):
    p, scale, month = panel(raw, dividend)
    cfg = CFG
    i = len(p.time)-2
    day = p.time[i]
    held, projected = {}, {}
    nav, trades = lab.run(p,cfg,(START + pd.Timedelta(days=1),day),positions=held)
    _, preview = lab.run(p,cfg,(START + pd.Timedelta(days=1),p.time[-1]),positions=projected)
    reasons = {r.code: REASONS[r.reason] for r in preview.itertuples() if r.exit > day}
    def stock(j, sign, k):
        code = p.codes[j]
        return dict(code=code,name=names[code],side=int(sign),grade=f"{sign*p.model.iat[k,j]:+.3f}")
    def position(j, sign, entry, n, k, end, mark, reason, closed=False):
        t = p.codes[j]
        borrow = (p.days[k+1:end+1] @ p.mark[k:end,j])*cfg.borrow/365 if sign < 0 else 0
        cost = cfg.cost*(entry + (mark if closed else 0))
        return dict(**stock(j,sign,k-1), entry=str(p.time[k].date()),price=round(entry/scale.at[p.time[k],t],5),
                    mark=round(mark/scale.at[p.time[end],t],5),age=int(end-k+1),
                    pnl=float(n*(sign*(mark-entry)-cost-borrow)),reason=reason)
    holds = [position(j,s,e,n,k,i,p.mark[i,j],reasons.get(p.codes[j],"")) for j,(s,e,n,k,*_) in held.items()]
    deals = []
    for r in trades.tail(30).iloc[::-1].itertuples():
        h = position(p.codes.index(r.code), r.side,r.price,r.units,p.time.get_loc(r.entry),p.time.get_loc(r.exit),r.fill,REASONS[r.reason],True)
        deals.append(dict(**h,exit=str(r.exit.date()),exit_price=h["mark"]))
    picks = []
    for j,s in p.orders[cfg.entry,cfg.learn][i]:
        action = "持仓中" if j in held else "拟开仓" if j in projected else "市场过滤" if p.state[i]!=s else "候补"
        picks.append(dict(**stock(j,s,i),close=round(p.mark[i,j]/scale.at[day,p.codes[j]],5),
                          strength=float(p.ret.iat[i,j]*s),z=float(p.z.iat[i,j]),action=action))
    curve = [dict(date=str(START.date()), equity=1e6)] + [dict(date=str(r.Index.date()),equity=r.equity) for r in nav.itertuples()]
    eq = curve[-1]["equity"]
    return dict(version="V2",day=str(day.date()),capital=1e6,equity=eq,daily=eq-curve[max(0,len(curve)-2)]["equity"],
                net=float(nav.net.iloc[-1]*eq) if len(nav) else 0,nav=curve,holds=holds,trades=deals,
                entries=[x for x in holds if x["entry"]==str(day.date())],exits=[x for x in deals if x["exit"]==str(day.date())],
                picks=picks,total=int(p.member.iloc[i].sum()),month=month,
                regime={0:"空仓等待",1:"只做多",-1:"只做空"}[p.state[i]],breadth=float(p.breadth.iloc[i]),
                trend=float(p.idx.close.iloc[i]/p.idx.close.iloc[i-59:i+1].mean()-1))
