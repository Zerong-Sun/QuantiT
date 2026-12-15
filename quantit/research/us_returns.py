"""Convert Sina's cash-offset chart prices to a dividend-reinvested return proxy."""
from __future__ import annotations

import json

import pandas as pd
import requests


def download_actions(root, symbol):
    target = root/f"actions_{symbol}.json"
    if not target.exists():
        url = f"https://finance.sina.com.cn/us_stock/company/reinstatement/{symbol}_qfq.js"
        r = requests.get(url,timeout=20)
        r.raise_for_status()
        data,_ = json.JSONDecoder().raw_decode(r.text.split("=",1)[1].lstrip())
        if not data["data"]:
            raise ValueError(symbol)
        target.write_text(json.dumps(data["data"]))


def reinvest(frame, actions):
    """P_adj=P_raw*f+c. Use changes in P_adj over split-scaled prior price, not P_adj."""
    steps = pd.DataFrame(actions).set_index("d").astype(float).sort_index()
    steps.index = pd.to_datetime(steps.index)
    scale = steps.reindex(frame.index,method="ffill")
    if scale.isna().any().any() or (scale.f<=0).any():
        raise ValueError("Incomplete adjustment history")
    px = frame.close-scale.c
    ret = frame.close.diff()/px.shift()
    if (px <= 0).any() or (ret <= -1).any():
        raise ValueError("Inconsistent cash offset")
    nav = 100*(1+ret.fillna(0)).cumprod()
    out = frame.copy()
    out["raw_close"] = px/scale.f
    for key in ("open","high","low","close"):
        out[key] = nav.shift()*(frame[key]-scale.c.shift())/px.shift()
        out.loc[frame.index[0],key] = 100*(frame[key].iloc[0]-scale.c.iloc[0])/px.iloc[0]
    return out


def adjusted(root, symbol, frame):
    return reinvest(frame,json.loads((root/f"actions_{symbol}.json").read_text()))
