"""NYSE-session paper trading only. Frozen closes, next-open execution."""

from pathlib import Path
import sys, fcntl, json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import pandas as pd
import numpy as np
import exchange_calendars as xc
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "research/us-auto"))
from feed_us import HOME, ROOT, CODES, quotes, days
from model_us import START, panel, lab, FIELDS
from risk_us import focus

NY = ZoneInfo("America/New_York")
CAL = xc.get_calendar("XNYS")
CFG = lab.Params(**json.loads((ROOT / "paper.json").read_text()))
WHY = dict(stop="ATR 止损", take="ATR 止盈", time="持有到期", regime="市场方向改变")


def write(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False))
    tmp.replace(path)


def schedule(day):
    if not CAL.is_session(day):
        return []
    start = CAL.session_open(day).astimezone(NY)
    end = CAL.session_close(day).astimezone(NY)
    times = [start + timedelta(minutes=m) for m in range(10, 390, 60)]
    return [d.strftime("%H:%M") for d in times if d < end - timedelta(minutes=15)] + [
        (end + timedelta(minutes=i)).strftime("%H:%M") for i in (-15, 20)
    ]


def due(now):
    day = now.date().isoformat()
    slots = schedule(day)
    ready = [s for s in slots if s <= now.strftime("%H:%M")]
    if not ready:
        day = str(
            CAL.date_to_session(
                str(now.date() - timedelta(days=1)), direction="previous"
            ).date()
        )
        slots = ready = schedule(day)
    return day, ready[-1], ready[-1] == slots[-1]


def validate(row, prior):
    o, h, l, c, v = row
    if not (0 < l <= min(o, c) <= max(o, c) <= h and v > 0 and 0.55 < o / prior < 1.6):
        raise ValueError("美股价格异常，需核查公司行动")


def live(q, now, final, day):
    result = {}
    for t, v in q.items():
        stamp = datetime.strptime(v[30], "%Y-%m-%d %H:%M:%S").replace(tzinfo=NY)
        if (
            str(stamp.date()) != day
            or (final and stamp < CAL.session_close(day))
            or (not final and abs((now - stamp).total_seconds()) > 1200)
        ):
            raise ValueError(t + " 行情未更新至对应时段")
        result[t] = [float(v[k]) for k in [5, 33, 34, 3, 6]]
    return result


def load(day, final, now):
    x = pd.read_csv(ROOT / "seed.csv", header=[0, 1], index_col=0, parse_dates=True)
    if day < START:
        return x
    sessions = [str(d.date()) for d in CAL.sessions_in_range(START, day)]
    missing = [d for d in sessions if not (HOME / (d + ".json")).exists()]
    q = quotes() if missing else {}
    past = [d for d in missing if d < str(now.date())]
    if past:
        with ThreadPoolExecutor(5) as pool:
            archive = dict(zip(CODES, pool.map(days, [q[t][2] for t in CODES])))
    for d in sessions:
        path = HOME / (d + ".json")
        if path.exists():
            bars = json.loads(path.read_text())
        elif d in past:
            bars = {t: archive[t][d] for t in CODES}
        else:
            bars = live(q, now, final, d)
        for t, row in bars.items():
            o, h, l, c, v = row
            if (
                not (l <= o <= h)
                and 0 < l <= c <= h
                and o > 0
                and l * 0.99 <= o <= h * 1.01
            ):
                # Some intraday feeds exclude the opening auction from the regular range.
                ref = days(q[t][2]).get(d) if q else None
                if ref and ref[0] == o:
                    row[1], row[2] = max(h, o), min(l, o)
            try:
                validate(row, x[t].raw_close.iloc[-1])
            except ValueError as e:
                raise ValueError(f"{t} {e}") from e
        x.loc[pd.Timestamp(d)] = [z for t in CODES for z in [*bars[t], bars[t][3]]]
        if not path.exists() and (d != day or final):
            write(path, bars)
    return x


def report(x, slot, final, now):
    x = x.copy()
    day = x.index[-1]
    next_day = CAL.next_session(day).tz_localize(None)
    x.loc[next_day] = x.iloc[-1]
    p = focus(panel(x), 6)
    i = len(p.time) - 2
    held, planned = {}, {}
    nav, tr = lab.run(p, CFG, (START, day), positions=held)
    _, preview = lab.run(p, CFG, (START, next_day), positions=planned)
    exits = {z.code: WHY[z.reason] for z in preview.itertuples() if z.exit > day}

    def pnl(j, k, end, s, n, price, mark, closed):
        loan = (
            (p.days[k + 1 : end + 1] @ p.mark[k:end, j]) * CFG.borrow / 365
            if s < 0
            else 0
        )
        return float(
            n
            * (s * (mark - price) - loan - CFG.cost * (price + (mark if closed else 0)))
        )

    holds = []
    for j, (s, e, n, k, atr, _) in held.items():
        t = p.codes[j]
        holds.append(
            dict(
                code=t,
                side=s,
                entry=str(p.time[k].date()),
                price=e,
                mark=p.mark[i, j],
                age=int(i - k + 1),
                pnl=pnl(j, k, i, s, n, e, p.mark[i, j], False),
                reason=exits.get(t, "持有"),
                stop=e * (1 - s * 2 * atr),
                take=e * (1 + s * 3 * atr),
            )
        )
    trades = []
    for z in tr.tail(30).iloc[::-1].itertuples():
        trades.append(
            dict(
                code=z.code,
                side=z.side,
                entry=str(z.entry.date()),
                exit=str(z.exit.date()),
                price=z.price,
                fill=z.fill,
                reason=WHY[z.reason],
                pnl=pnl(
                    p.codes.index(z.code),
                    p.time.get_loc(z.entry),
                    p.time.get_loc(z.exit),
                    z.side,
                    z.units,
                    z.price,
                    z.fill,
                    True,
                ),
            )
        )
    picks = []
    reg = int(p.state[i])
    streak = 0
    for v in reversed(p.state[: i + 1]):
        if v != reg:
            break
        streak += 1
    momentum = p.idx.close.iloc[i] / p.idx.close.iloc[i - 20] - 1
    for j, s in p.orders["trend", True][i]:
        t = p.codes[j]
        action = (
            "持仓待平"
            if t in exits
            else (
                "持有"
                if j in held
                else (
                    "拟开仓"
                    if j in planned
                    else (
                        "市场过滤"
                        if s != reg
                        else "等待确认" if streak < 6 or momentum * s <= 0 else "候补"
                    )
                )
            )
        )
        picks.append(
            dict(
                code=t,
                side=s,
                price=float(p.raw.iat[i, j]),
                score=float(abs(p.scores["trend"].iat[i, j])),
                change=float(p.ret.iat[i, j]),
                action=action,
            )
        )
    curve = [dict(day=str(z.Index.date()), equity=z.equity) for z in nav.itertuples()]
    eq = curve[-1]["equity"] if curve else 1e6
    return dict(
        day=str(day.date()),
        slot=slot,
        final=final,
        stamp=now.isoformat(timespec="minutes"),
        slots=schedule(str(next_day.date()) if final else str(day.date())),
        nextDay=str(next_day.date()),
        picks=picks,
        holds=holds,
        trades=trades,
        nav=curve,
        equity=eq,
        daily=eq - (curve[-2]["equity"] if len(curve) > 1 else 1e6),
        gross=float(nav.gross.iloc[-1]) if len(nav) else 0,
        total=len(p.codes),
        reg=reg,
        streak=streak,
        momentum=float(momentum),
        breadth=float(p.breadth.iloc[i]),
        spy=float(p.idx.close.iloc[i]),
        distance=float(
            p.idx.close.iloc[i] / p.idx.close.iloc[i - 59 : i + 1].mean() - 1
        ),
    )


def tick(now):
    day, slot, final = due(now)
    key = day + "_" + slot.replace(":", "")
    path = HOME / "report.json"
    old = json.loads(path.read_text()) if path.exists() else {}
    if old.get("key") != key:
        data = report(load(day, final, now), slot, final, now)
        if day != data["day"]:
            raise ValueError("行情日期不一致")

        def fills(r):
            return (
                [(h["code"], h["side"], h["price"]) for h in r["holds"]],
                [(z["code"], z["fill"]) for z in r["trades"] if z["exit"] == day],
            )

        if old.get("day") == day and fills(old) != fills(data):
            raise ValueError("开盘成交与时段记录不一致")
        data["key"] = key
        write(HOME / "history" / (key + ".json"), data)
        data["history"] = [r for r in old.get("history", []) if r["day"] == day] + [
            {
                k: data[k]
                for k in (
                    "day",
                    "slot",
                    "final",
                    "picks",
                    "breadth",
                    "reg",
                    "streak",
                    "momentum",
                    "distance",
                    "spy",
                )
            }
        ]
        write(path, data)
    write(
        HOME / "status.json", dict(stamp=now.isoformat(timespec="minutes"), error=None)
    )


if __name__ == "__main__":
    (HOME / "history").mkdir(parents=True, exist_ok=True)
    with (HOME / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        now = datetime.now(NY)
        try:
            tick(now)
        except Exception as exc:
            write(
                HOME / "status.json",
                dict(
                    stamp=now.isoformat(timespec="minutes"),
                    error=str(exc)[:250] or type(exc).__name__,
                ),
            )
            raise
        finally:
            from value_us import publish

            publish(*due(now), now, CAL)
