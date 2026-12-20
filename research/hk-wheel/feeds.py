from pathlib import Path
import io
import requests
import pandas as pd
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parent
CACHE = Path.home() / ".quantit/hk-wheel"
CACHE.mkdir(exist_ok=True, parents=True)
SYMS = dict(
    zip(
        "TENCT ALIBA XIAMI MTUAN SMIC HSBC BYD PINAN HKEX AIA CCB ICBC BOCL CNOOC PETCH CMOB GEELY JDCOM BAIDU KUASO ZIJIN CLIFE LENOV TRIP".split(),
        "00700 09988 01810 03690 00981 00005 01211 02318 00388 01299 00939 01398 03988 00883 00857 00941 00175 09618 09888 01024 02899 02628 00992 09961".split(),
        strict=True,
    )
)
URL = "https://www.hkex.com.hk/eng/services/trading/securities/securitieslists/ListOfSecurities.xlsx"


def roster(data):
    x = pd.read_excel(io.BytesIO(data), header=None, dtype=str)
    w = x[(x[2] == "Derivative Warrants") & (x[16] == "HKD")].copy()
    name = w[1].str.extract(r"^..-?([A-Z0-9]+) *@E([CP])")
    w["stock"] = name[0].map(SYMS)
    w["side"] = name[1].map({"C": 1, "P": -1})
    w = w.dropna(subset=["stock", "side"])
    return pd.DataFrame(
        dict(
            code=w[0],
            name=w[1],
            stock=w.stock,
            side=w.side.astype(int),
            expiry=pd.to_datetime(w[6], format="%d/%m/%Y"),
            lot=w[4].str.replace(",", "").astype(int),
        )
    ).set_index("code")


def hourly(t, span="2y"):
    url = f"https://query2.finance.yahoo.com/v8/finance/chart/{t[1:]}.HK?range={span}&interval=60m"
    d = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15).json()[
        "chart"
    ]["result"][0]
    ts = (
        pd.to_datetime(d["timestamp"], unit="s", utc=True)
        .tz_convert("Asia/Hong_Kong")
        .tz_localize(None)
    )
    f = pd.DataFrame(d["indicators"]["quote"][0], index=ts)
    return f[(ts.minute == 30) & (ts.hour >= 9) & (ts.hour <= 15)].sort_index().dropna()


def daily(t):
    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=hk{t},day,,,250,"
    d = requests.get(url, timeout=12).json()["data"]["hk" + t]["day"]
    return (
        pd.DataFrame(
            [r[:6] for r in d], columns="day open close high low volume".split()
        )
        .set_index("day")
        .astype(float)
    )


def save(pair):
    fn, t = pair
    try:
        path = CACHE / (fn.__name__ + t + ".csv")
        if not path.exists():
            f = fn(t)
            if len(f):
                f.to_csv(path)
    except Exception as e:
        print(t, str(e)[:60], flush=True)


if __name__ == "__main__":
    w = pd.read_csv(
        ROOT / "contracts.csv",
        dtype={"stock": str, "code": str},
        parse_dates=["expiry"],
    ).set_index("code")
    print(len(w), w.groupby("stock").size(), flush=True)
    # All contracts through June 2027.
    pool = w[w.expiry.between("2026-12-18", "2027-06-30")]
    subset = pool
    print(len(subset), flush=True)
    with ThreadPoolExecutor(5) as pool:
        list(
            pool.map(
                save,
                [(hourly, t) for t in SYMS.values()]
                + [(daily, t) for t in subset.index],
            )
        )
