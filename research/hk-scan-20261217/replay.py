"""HK daily paper simulation. No orders. Run from any directory with Python 3.9+."""

import json, re
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.signal import savgol_coeffs

ROOT = Path(__file__).resolve().parent
CFG = json.loads((ROOT / "rules.json").read_text())
GRADES = ["B+", "A", "A+", "AA"]


def dividend(info):
    note = info.get("FHcontent", "")
    hk = re.findall(r"([0-9.]+)港元", note)
    if not note:
        return 0.0
    if hk:
        return sum(map(float, hk))
    return 7.8 * sum(map(float, re.findall(r"([0-9.]+)美元", note)))


def signals(d, cfg):
    c = d.close
    # Continuous forward index. Cash payouts booked separately in the ledger.
    x = c / (1 - d.dividend / c.shift()).fillna(1).cumprod()

    def sg(n, k):
        w = savgol_coeffs(n, 2, pos=n - 1, deriv=k, use="dot")
        return np.log(x).rolling(n).apply(lambda a: a @ w, raw=True) * 100

    s, a, l = sg(11, 1), sg(11, 2), sg(21, 1)
    z = (x - x.rolling(60).mean()) / x.rolling(60).std()
    gap = x.shift().rolling(20).mean() / x - 1
    loc = (c - d.low) / (d.high - d.low).replace(0, np.nan)
    change = x.pct_change(fill_method=None)
    liq = c * d.volume
    good = (liq >= cfg["min_turnover"]) & z.notna() & (c >= 1)
    edge = cfg["close_location"]
    bull = good & (s > 0) & (a > 0) & (change > 0) & (loc >= edge)
    bear = good & (s < 0) & (a < 0) & (change < 0) & (loc <= 1 - edge) & (gap > 0)
    side = bull.astype(int) - bear.astype(int)
    trend = l.diff() * side > 0
    breakout = ((side == 1) & (c > d.high.shift() - d.dividend)) | (
        (side == -1) & (c < d.low.shift() - d.dividend)
    )
    setup = ((side == 1) & (gap > 0.01) & (z <= -1)) | ((side == -1) & (z > -1))
    points = trend.astype(int) + breakout.astype(int) + setup.astype(int)
    return d.assign(
        short_slope=s,
        acc=a,
        slow=l,
        z=z,
        gap=gap,
        loc=loc,
        liq=liq,
        side=side,
        trend=trend,
        breakout=breakout,
        setup=setup,
        grade=points.map(dict(enumerate(GRADES))).where(side != 0, ""),
        strength=abs(change),
    )


def load():
    raw = json.loads((ROOT / "bars.json").read_text())
    marks = json.loads((ROOT / "marks.json").read_text())
    for t, r in marks.items():
        assert (
            raw[t][-1][0] == "2026-12-17"
            and abs(float(raw[t][-1][1]) - float(r[1])) < 0.01
        )
        raw[t][-1][1:6] = r[1:6]
    return build_book(raw), raw


def build_book(raw):
    pre = pd.read_csv(ROOT / "july.csv", index_col=0)
    cal = [r[0] for r in raw["HSI"]]
    frames = []
    for t in pre:
        rows = [r[:6] + [dividend(r[6] if len(r) > 6 else {})] for r in raw[t]]
        d = (
            pd.DataFrame(
                rows, columns="date open close high low volume dividend".split()
            )
            .set_index("date")
            .astype(float)
            .reindex(cal)
        )
        d = pd.concat([pre[t].rename("close").to_frame(), d])
        frames.append(signals(d, CFG).assign(code=t))
    table = pd.concat(frames).rename_axis("date").reset_index()
    return {
        day: g.set_index("code") for day, g in table.groupby("date") if day in cal
    }


def ranked(frame, cfg):
    u = frame[frame.grade.isin(cfg["priority"])].copy()
    u["order"] = u.grade.map({k: i for i, k in enumerate(cfg["priority"])})
    return u.reset_index().sort_values(
        ["order", "strength", "liq", "code"], ascending=[True, False, False, True]
    )


def exit_reason(h, r, cfg):
    sign = h["side"]
    ret = sign * ((h["mark"] + h["div"]) / h["price"] - 1)
    return (
        "止损"
        if ret <= -cfg["stop"]
        else "止盈"
        if ret >= cfg["take"]
        else "反向"
        if sign * r.short_slope < 0
        else "到期"
        if h["age"] >= cfg["sessions"]
        else ""
    )


def simulate(book, cfg, mode="both"):
    cash = cfg["capital"]
    pos = {}
    trades = []
    nav = []
    dates = list(book)
    for i, day in enumerate(dates):
        if day < cfg["start"]:
            continue
        prev = dates[i - 1]
        past, now = book[prev], book[day]
        nav0 = nav[-1]["equity"] if nav else cash
        closed = set()
        for t, h in list(pos.items()):
            r = past.loc[t]
            b = now.loc[t]
            sign = h["side"]
            # Exit decision uses yesterday's close, before today's dividend.
            reason = exit_reason(h,r,cfg)
            borrow = (
                h["units"]
                * h["mark"]
                * cfg["borrow"]
                * (pd.Timestamp(day) - pd.Timestamp(prev)).days
                / 365
                if sign < 0
                else 0
            )
            div = 0 if pd.isna(b.dividend) else b.dividend
            cash += sign * div * h["units"] - borrow
            h["div"] += div
            h["cost"] += borrow
            if reason and b.open > 0:
                gross = b.open * h["units"]
                fee = gross * cfg["one_way"]
                cash += sign * gross - fee
                h["cost"] += fee
                trades.append(
                    dict(
                        h,
                        exit=day,
                        exit_price=b.open,
                        reason=reason,
                        pnl=sign * h["units"] * (b.open + h["div"] - h["price"])
                        - h["cost"],
                    )
                )
                del pos[t]
                closed.add(t)
        slots = cfg["slots"] - len(pos)
        for r in ranked(past, cfg).itertuples():
            if not slots:
                break
            t = r.code
            if (
                t in pos
                or t in closed
                or (mode == "long" and r.side < 0)
                or (mode == "short" and r.side > 0)
            ):
                continue
            if t in cfg.get("exclude", []):
                continue
            price = now.at[t, "open"]
            if not price > 0:
                continue
            amount = nav0 / cfg["slots"]
            fee = amount * cfg["one_way"]
            cash -= r.side * amount + fee
            pos[t] = dict(
                code=t,
                grade=r.grade,
                side=r.side,
                signal=prev,
                entry=day,
                price=price,
                units=amount / price,
                age=0,
                div=0.0,
                cost=fee,
                mark=price,
            )
            slots -= 1
        for t, h in pos.items():
            if now.at[t, "close"] > 0:
                h["mark"] = now.at[t, "close"]
            h["age"] += 1
        values = [h["units"] * h["mark"] * h["side"] for h in pos.values()]
        nav.append(
            dict(
                date=day,
                equity=cash + sum(values),
                gross=sum(map(abs, values)),
                net=sum(values),
                positions=len(pos),
            )
        )
    holds = [
        dict(
            h,
            pnl=h["side"] * h["units"] * (h["mark"] + h["div"] - h["price"])
            - h["cost"],
        )
        for h in pos.values()
    ]
    df = pd.DataFrame(nav).set_index("date")
    assert np.isclose(
        df.equity.iloc[-1] - cfg["capital"], sum(h["pnl"] for h in trades + holds)
    )
    return df, pd.DataFrame(trades), pd.DataFrame(holds)


def main():
    book, raw = load()
    out = ROOT / "backtest"
    out.mkdir(exist_ok=True)

    def save(frame, name):
        frame.to_csv(
            out / (name + ".csv"),
            index=False,
            encoding="utf-8-sig",
            float_format="%.7f",
        )

    save(
        pd.concat(
            [
                ranked(v, CFG).assign(date=k, provisional=k == max(book))
                for k, v in book.items()
                if k >= "2026-09-30"
            ]
        ),
        "signals",
    )
    results = []
    for label, mode, mods in [
        ("主策略", "both", {}),
        ("仅多", "long", {}),
        ("仅空", "short", {}),
        ("双倍成本", "both", {"one_way": 0.005, "borrow": 0.06}),
        ("剔除两大赢家股票", "both", {"exclude": ["09660", "00992"]}),
        ("反序", "both", {"priority": GRADES}),
    ] + [
        ("仅前" + str(i) + "档", "both", {"priority": CFG["priority"][:i]})
        for i in (1, 2, 3)
    ]:
        cfg = {**CFG, **mods}
        df, tr, h = simulate(book, cfg, mode)
        v = np.r_[cfg["capital"], df.equity]
        results.append(
            [
                label,
                len(tr),
                len(h),
                100 * (v[-1] / v[0] - 1),
                100 * (v[-2] / v[0] - 1),
                100 * (v / np.maximum.accumulate(v) - 1).min(),
                100 * (tr.pnl > 0).mean(),
                100 * (df.gross / df.equity).mean(),
            ]
        )
        if label == "主策略":
            names = {
                k: v[-1]
                for k, v in json.loads((ROOT / "marks.json").read_text()).items()
            }
            for x in [tr, h]:
                x["name"] = x.code.map(names)
            save(tr, "trades")
            save(h, "holdings")
            m = [book[k] for k in df.index]
            df["equal"] = (
                cfg["capital"]
                * pd.DataFrame(
                    [
                        (x.close + sum(b.dividend.fillna(0) for b in m[1 : i + 1]))
                        / m[0].open
                        for i, x in enumerate(m)
                    ]
                )
                .ffill()
                .mean(axis=1)
                .values
            )
            idx = (
                pd.DataFrame(
                    [x[:3] for x in raw["HSI"]], columns=["date", "open", "close"]
                )
                .set_index("date")
                .astype(float)
                .loc[df.index]
            )
            df["HSI"] = cfg["capital"] * idx.close / idx.open.iloc[0]
            save(df.reset_index(), "nav")
            print(
                df.tail(2),
                tr.groupby(["side", "grade"]).pnl.agg(["count", "sum", "mean"]),
                h[["code", "entry", "side", "grade", "pnl"]],
            )
    summary = pd.DataFrame(
        results,
        columns="策略 平仓 未平 总收益% 昨收累计% 最大回撤% 平仓胜率% 平均总仓位%".split(),
    )
    print(summary.round(3).to_string(index=False))
    save(summary, "summary")


if __name__ == "__main__":
    main()
