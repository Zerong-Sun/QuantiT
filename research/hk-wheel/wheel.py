"""Standalone derivative-warrant paper sleeve, no broker integration."""

from concurrent.futures import ThreadPoolExecutor
import json
import pandas as pd
import requests
from feeds import ROOT, CACHE, SYMS, hourly, daily, roster, URL
from signals import features, signals
from study import liquid

COST = 0.015
START = "2026-12-17"
CAPITAL = 1000000


def write(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False))
    tmp.replace(path)


def ledger(prev, day, quotes, hold=3, stop=None, take=None, *, cost=COST):
    cash = prev.get("cash", CAPITAL)
    holds = []
    trades = prev.get("trades", [])[:]
    for pos in prev.get("holds", []):
        b = quotes[pos["code"]]
        ret = pos["mark"] / pos["buy"] - 1
        exit_now = (
            pos["age"] >= hold
            or (stop is not None and ret <= -stop)
            or (take is not None and ret >= take)
        )
        if exit_now and b.volume > 0 and b.open > 0:
            proceeds = pos["qty"] * b.open * (1 - cost)
            cash += proceeds
            trades.append(
                dict(
                    **pos,
                    exit=day,
                    sell=float(b.open),
                    pnl=float(proceeds - pos["paid"]),
                )
            )
        else:
            holds.append(
                dict(
                    pos,
                    age=pos["age"] + 1,
                    mark=float(b.close) if b.volume > 0 else pos["mark"],
                    stale=bool(b.volume <= 0),
                )
            )
    for pick in prev.get("orders", []):
        b = quotes[pick["code"]]
        if len(holds) >= 2 or not b.volume > 0 or not b.open > 0 or b.open < 0.08:
            continue
        qty = pick["qty"]
        paid = float(qty * b.open * (1 + cost))
        if paid > min(10000, cash) or qty > b.volume:
            continue
        cash -= paid
        holds.append(
            dict(
                **pick,
                entry=day,
                paid=paid,
                buy=float(b.open),
                age=1,
                mark=float(b.close),
                stale=False,
            )
        )
    return dict(
        holds=holds,
        cash=float(cash),
        equity=float(cash + sum(p["qty"] * p["mark"] for p in holds)),
        trades=trades,
    )


def refresh(t, when, final):
    path = CACHE / f"hourly{t}.csv"
    archive = path
    path = CACHE / f"recent{t}.csv"
    source = path if path.exists() else archive
    old = (
        pd.read_csv(source, index_col=0, parse_dates=True)
        if source.exists()
        else pd.DataFrame()
    )
    new = hourly(t, "1mo" if len(old) > 500 else "2y")
    f = pd.concat([old, new]).sort_index(kind="stable")
    f = f[~f.index.duplicated(keep="last")]
    f = f[f.index <= when]
    if f.empty or f.index[-1].date() != when.date():
        raise ValueError(t + " 小时线未更新")
    if final and f.index[-1].hour < when.hour - 1:
        raise ValueError(t + " 小时线缺尾盘")
    tmp = path.with_suffix(".tmp")
    f.to_csv(tmp)
    tmp.replace(path)
    d = features(f)
    r = d.iloc[-1]
    return dict(
        stock=t,
        move=float(r.move),
        ratio=float(r.ratio),
        side=int(signals(d, "turn", 0.06, 1.2).iloc[-1]),
        trend=bool(r.longtrend),
        turn=int(r.turn),
        asof=str(f.index[-1])[11:16],
    )


def shortlist(stock, side, day, next_day, w, get):
    group = w[
        (w.stock == stock)
        & (w.side == side)
        & ((w.expiry - next_day).dt.days.between(90, 183))
    ]
    choices = []
    with ThreadPoolExecutor(4) as pool:
        history = list(pool.map(get, group.index))
    for (code, r), f in zip(group.iterrows(), history):
        if day not in f.index or not liquid(f).at[day]:
            continue
        b = f.loc[day]
        qty = int(9000 / (b.close * (1 + COST) * r.lot)) * int(r.lot)
        if not qty:
            continue
        choices.append(
            dict(
                code=code,
                stock=stock,
                side=side,
                qty=qty,
                expiry=str(r.expiry.date()),
                grade="AA",
                price=float(b.close),
                amount=float(b.close * b.volume),
            )
        )
    return sorted(choices, key=lambda x: (-x["amount"], x["code"]))[:1]


def scan(day, slot, final, now, cal, *, rows=None, hold=3, folder=None, start=START):
    folder = CACHE if folder is None else folder
    current = pd.Timestamp(day)
    tomorrow = cal.next_session(day).tz_localize(None)
    prevday = str(cal.previous_session(day).date())
    path = folder / (prevday + ".json")
    # After a missed session replay only outstanding instructions. Never invent an entry signal.
    if day > start and not path.exists():
        files = sorted(p for p in folder.glob("????-??-??.json") if p.stem < day)
        if not files:
            raise ValueError("缺少轮证起始账本")
        back = json.loads(files[-1].read_text())
        for dt in cal.sessions_in_range(files[-1].stem, prevday)[1:]:
            k = str(dt.date())
            prices = {
                p["code"]: daily(p["code"]).loc[k]
                for p in back["holds"] + back["orders"]
            }
            back = dict(**ledger(back, k, prices, hold), orders=[], day=k, missed=True)
            write(folder / (k + ".json"), back)
    prev = json.loads(path.read_text()) if path.exists() else {}
    bars = {}

    def get(code):
        if code not in bars:
            f = daily(code)
            f.index = pd.to_datetime(f.index)
            bars[code] = f.loc[:day]
        return bars[code]

    quotes = {}
    for p in prev.get("holds", []) + prev.get("orders", []):
        quotes[p["code"]] = get(p["code"]).loc[current]
    account = ledger(prev, day, quotes, hold)
    close = cal.session_close(day).tz_convert("Asia/Hong_Kong").tz_localize(None)
    when = close if final else pd.Timestamp(now).tz_localize(None)
    if rows is None:
        with ThreadPoolExecutor(4) as pool:
            rows = list(pool.map(lambda t: refresh(t, when, final), SYMS.values()))
    rows.sort(key=lambda r: (-abs(r["side"]), -r["move"]))
    orders = []
    watch = [r for r in rows if r["side"]]
    if watch and final:
        res = requests.get(URL, timeout=20)
        res.raise_for_status()
        w = roster(res.content)
        if w.empty:
            raise ValueError("轮证名单缺失")
        for r in watch:
            if len(account["holds"]) + len(orders) >= 2:
                break
            if any(p["stock"] == r["stock"] for p in account["holds"]):
                continue
            orders += shortlist(r["stock"], r["side"], current, tomorrow, w, get)
    return dict(
        **account,
        day=day,
        slot=slot,
        stamp=now.strftime("%Y-%m-%d %H:%M"),
        final=final,
        rows=rows,
        orders=orders,
    )


def publish(home, now, cal, due):
    day, slot, final = due(now)
    report = home / "report.json"
    base = json.loads(report.read_text())
    if base.get("version") != "V2":
        return
    key = day + "_" + slot.replace(":", "")
    snap = CACHE / (key + ".json")
    try:
        if snap.exists():
            data = json.loads(snap.read_text())
        else:
            data = scan(day, slot, final, now, cal)
            if final:
                write(CACHE / (day + ".json"), data)
            write(snap, data)
    except Exception as e:
        data = dict(error=str(e)[:170] or type(e).__name__, day=day, slot=slot)
    if base.get("wheel") != data:
        write(report, dict(base, wheel=data))

    if "rows" in data and day >= "2026-12-18":
        publish_one_day(day, slot, final, now, cal, data["rows"])


def publish_one_day(day, slot, final, now, cal, rows):
    """Reuse the frozen signal snapshot, with separate positions and cash."""
    folder = CACHE / "one_day"
    folder.mkdir(exist_ok=True)
    snap = folder / (day + "_" + slot.replace(":", "") + ".json")
    if snap.exists():
        return
    try:
        result = scan(day, slot, final, now, cal, rows=list(rows), hold=1,
                      folder=folder, start="2026-12-18")
        if final:
            write(folder / (day + ".json"), result)
        write(snap, result)
    except Exception as exc:
        write(folder / "last_error.json", dict(day=day, slot=slot, error=str(exc)[:170]))
