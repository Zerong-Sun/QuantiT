"""Large and mid-cap scans, separate from the frozen paper portfolio."""

import json, io, re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd
import requests
from feed_us import HOME, ROOT, days

NY = ZoneInfo("America/New_York")
DATA = HOME / "value"
URL = "https://www.ssga.com/us/en/intermediary/etfs/library-content/products/fund-data/etfs/us/holdings-daily-us-en-{}.xlsx"
FUNDS = ["spy", "mdy", "spyv", "mdyv"]


def holdings(blobs):
    frames = {}
    dates = set()
    for t, b in zip(FUNDS, blobs):
        x = pd.read_excel(io.BytesIO(b), header=None)
        if x.iloc[1, 1].lower() != t:
            raise ValueError(t)
        dates.add(datetime.strptime(x.iloc[2, 1], "As of %d-%b-%Y").date().isoformat())
        z = x.iloc[5:, :6].copy()
        z.columns = ["name", "code", "id", "sedol", "weight", "sector"]
        z = z[
            z.code.astype(str).str.fullmatch(r"[A-Z]{1,5}(?:\.[AB])?")
            & (pd.to_numeric(z.weight, errors="coerce") > 0)
        ]
        frames[t] = z.set_index("code")
    if len(dates) != 1:
        raise ValueError("持仓日期不一致")
    out = {}
    for fund in ["spy", "mdy"]:
        for t, r in frames[fund].iterrows():
            out[t] = dict(
                name=r["name"], size=fund, value=t in frames[fund + "v"].index
            )
    for fund in ["spy", "mdy"]:
        for t, r in frames[fund + "v"].iterrows():
            if t not in out:
                out[t] = dict(name=r["name"], size=fund, value=True, extra=True)
    if len(out) < 850 or sum(a["value"] for a in out.values()) < 300:
        raise ValueError("名单不完整")
    return dict(date=dates.pop(), symbols=out)


def getfund(t):
    r = requests.get(URL.format(t), timeout=18)
    r.raise_for_status()
    return r.content


def batch(group):
    try:
        r = requests.get(
            "https://qt.gtimg.cn/q=" + ",".join("us" + s for s in group), timeout=8
        )
        r.raise_for_status()
        out = {}
        for line in r.content.decode("gbk", errors="replace").splitlines():
            v = line.split("~")
            if len(v) > 52:
                t = v[2].rsplit(".", 1)[0]
                if t in group:
                    out[t] = v
        return out
    except requests.RequestException:
        return {}


def universe(codes):
    data = {}
    with ThreadPoolExecutor(4) as pool:
        for part in pool.map(
            batch, [codes[i : i + 30] for i in range(0, len(codes), 30)]
        ):
            data.update(part)
    return data


def cache_bars(v):
    try:
        path = DATA / (v[2] + ".json")
        if not path.exists():
            bars = days(v[2])
            if len(bars) > 60:
                path.write_text(json.dumps(bars))
    except Exception:
        pass


import math
import numpy as np


def number(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def atomic(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, allow_nan=False, ensure_ascii=False))
    tmp.replace(path)


def roster(day):
    dest = DATA / "roster.json"
    old = json.loads((dest if dest.exists() else ROOT / "universe.json").read_text())
    if old.get("checked") != day:
        try:
            with ThreadPoolExecutor(4) as pool:
                new = holdings(list(pool.map(getfund, FUNDS)))
            if old["date"] <= new["date"] <= day:
                old = new
            else:
                raise ValueError("名单日期不匹配")
            old["checked"] = day
            atomic(dest, old)
        except Exception:
            old["warning"] = "名单更新失败，沿用上次持仓"
    return old


def analyse(t, meta, v, bars, day, prior, now, final):
    r = dict(**meta, code=t, status="缺报价", side=0, focus=False)
    if not v:
        return r
    stamp = datetime.strptime(v[30], "%Y-%m-%d %H:%M:%S").replace(tzinfo=NY)
    if (
        str(stamp.date()) != day
        or (not final and abs((now - stamp).total_seconds()) > 1200)
        or (final and stamp < final)
    ):
        return dict(r, status="报价延迟")
    price, prev, hi, lo, vol, pe, pb, div = [
        number(v[i]) for i in (3, 4, 33, 34, 6, 39, 51, 52)
    ]
    if (
        not all(x and x > 0 for x in [price, prev, hi, lo, vol])
        or not lo <= price <= hi
    ):
        return r
    r.update(
        price=price,
        change=100 * (price / prev - 1),
        pe=pe,
        pb=pb,
        div=div,
        time=v[30][11:19],
        status="日线不足",
    )
    # P/E and P/B are required. Dividend yield only contributes a capped bonus.
    if pe and pb and pe > 0 and pb > 0:
        r["score"] = round(
            50 * min(1, 10 / pe)
            + 35 * min(1, 1.5 / pb)
            + 15 * min(1, max(0, div or 0) / 5),
            1,
        )
        r["cheap"] = bool(meta["value"] and 4 <= pe <= 18 and pb <= 3)
    hist = [b for k, b in sorted(bars.items()) if k < day][-65:]
    if prior not in bars or len(hist) < 65:
        return r
    c = np.array([b[3] for b in hist] + [price], dtype=float)
    if (
        not np.isfinite(c).all()
        or c.min() <= 0
        or abs(c[-2] / prev - 1) > 0.02
        or np.max(abs(c[1:] / c[:-1] - 1)) > 0.35
    ):
        return dict(r, status="价格待核")
    ma20 = c[-20:].mean()
    ma60 = c[-60:].mean()
    turnover = np.median([b[3] * b[4] for b in hist[-20:]])
    r.update(
        ma20=round(float(ma20), 2),
        ma60=round(float(ma60), 2),
        d20=round(float(price / ma20 - 1) * 100, 2),
        status="观察",
    )
    loc = (price - lo) / (hi - lo) if hi > lo else 0.5
    if turnover < 2e7 or price < 5:
        return dict(r, status="流动性过滤")
    mom = c[-6] / c[0] - 1
    sd = np.std(c[-20:] / c[-21:-1] - 1, ddof=1)
    for s in (1, -1):
        if (
            price * vol >= 1e8
            and 0.005 <= sd <= 0.08
            and s * mom > 0.04
            and s * (price - ma60) > 0
            and s * (price - c[-6]) > 0
            and s * (price - prev) > 0
            and s * (loc - 0.5) > 0.1
        ):
            r["side"] = s
    if r.get("cheap"):
        if (
            price > ma60
            and abs(price / ma20 - 1) <= 0.03
            and price > prev
            and loc >= 0.6
        ):
            r.update(focus=True, status="价值回稳")
        elif price <= ma60:
            r["status"] = "等待修复"
        elif price > 1.03 * ma20:
            r["status"] = "等待回踩"
        else:
            r["status"] = "等待企稳"
    return r


def scan(day, slot, final, now, cal):
    book = roster(day)
    q = universe(list(book["symbols"]))
    prior = str(cal.previous_session(day).date())
    close = cal.session_close(day) if final else None

    def one(item):
        t, meta = item
        v = q.get(t)
        try:
            bars = {}
            if v:
                path = DATA / (v[2] + ".json")
                if path.exists():
                    bars = json.loads(path.read_text())
                if prior not in bars:
                    try:
                        bars = days(v[2])
                        atomic(path, bars)
                    except (requests.RequestException, KeyError, ValueError):
                        pass
                if (
                    final
                    and v[30][:10] == day
                    and datetime.strptime(v[30], "%Y-%m-%d %H:%M:%S").replace(tzinfo=NY)
                    >= close
                ):
                    bar = [number(v[k]) for k in (5, 33, 34, 3, 6)]
                    if all(n and n > 0 for n in bar):
                        bars[day] = bar
                        atomic(path, dict(sorted(bars.items())[-120:]))
            return analyse(t, meta, v, bars, day, prior, now, close)
        except Exception:
            return dict(**meta, code=t, status="数据待核", side=0, focus=False)

    with ThreadPoolExecutor(6) as pool:
        rows = list(pool.map(one, book["symbols"].items()))
    rows.sort(
        key=lambda r: (
            not r["focus"],
            not r.get("cheap"),
            "ma60" not in r,
            -r.get("score", -1),
            r["code"],
        )
    )
    return dict(
        day=day,
        slot=slot,
        stamp=now.isoformat(timespec="minutes"),
        asof=book["date"],
        warning=book.get("warning"),
        rows=rows,
        valid=sum("ma60" in r for r in rows),
    )


def publish(day, slot, final, now, cal):
    DATA.mkdir(parents=True, exist_ok=True)
    path = HOME / "report.json"
    key = day + "_" + slot.replace(":", "")
    dest = DATA / ("value_" + key + ".json")
    if dest.exists():
        data = json.loads(dest.read_text())
    else:
        data = scan(day, slot, final, now, cal)
        if data["valid"] >= len(data["rows"]) * 0.97:
            atomic(dest, data)
        else:
            data["warning"] = "可用日线低于 97%，正在重试"
    report = json.loads(path.read_text())
    if report.get("value") != data:
        atomic(path, dict(report, value=data))


if __name__ == "__main__":
    DATA.mkdir(exist_ok=True, parents=True)
    atomic(ROOT / "universe.json", holdings([getfund(t) for t in FUNDS]))
