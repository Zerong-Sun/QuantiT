from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import requests, json
import pandas as pd

ROOT = Path(__file__).resolve().parent
HOME = Path.home() / ".quantit/us-auto"
BASE = HOME.parent / "research/factor_lab"
MEM = pd.read_csv(ROOT / "members.csv", index_col=0)
CODES = [
    t
    for t in MEM
    if MEM.at["2026-12", t] == 1 and t not in {"SQ", "ADBE", "MRNA", "SMCI"}
] + ["SPY"]


def quotes():
    data = {}
    for k in range(0, len(CODES), 30):
        r = requests.get(
            "https://qt.gtimg.cn/q=" + ",".join("us" + s for s in CODES[k : k + 30]),
            timeout=10,
        )
        r.raise_for_status()
        for line in r.content.decode("gbk", errors="replace").splitlines():
            v = line.split("~")
            if len(v) > 35:
                data[v[2].split(".")[0]] = v
    if set(CODES) != set(data):
        raise ValueError("缺少美股报价 " + str(set(CODES) - set(data)))
    return data


def days(ticker):
    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=us{ticker},day,,,120,"
    rows = requests.get(url, timeout=12).json()["data"]["us" + ticker]["day"]
    return {r[0]: list(map(float, [r[1], r[3], r[4], r[2], r[5]])) for r in rows}


if __name__ == "__main__":
    q = quotes()
    print(len(q), set(v[30][:10] for v in q.values()), flush=True)

    def get(t):
        try:
            return days(q[t][2])
        except Exception as e:
            print(t, str(e)[:100], flush=True)

    with ThreadPoolExecutor(5) as pool:
        h = dict(zip(CODES, pool.map(get, CODES)))
    (ROOT / "tail.json").write_text(
        json.dumps(
            {
                s: {k: v for k, v in x.items() if k >= "2026-12-14"}
                for s, x in h.items()
                if x
            }
        )
    )
