"""Refresh provisional marks only for the dated 17 December replay."""

import json, requests
from pathlib import Path
from datetime import datetime

root = Path(__file__).resolve().parent
codes = list(json.loads((root / "bars.json").read_text()))[:115] + ["HSI"]
data = {}
for i in range(0, len(codes), 25):
    for line in (
        requests.get(
            "https://qt.gtimg.cn/q=" + ",".join("r_hk" + x for x in codes[i : i + 25]),
            timeout=10,
        )
        .content.decode("gbk")
        .splitlines()
    ):
        v = line.split("~")
        if len(v) > 37:
            assert v[30].startswith("2026/12/17") and float(v[3]) > 0
            data[v[2]] = [v[j] for j in [30, 5, 3, 33, 34, 6, 1]]
assert set(data) == set(codes)
(root / "marks.json").write_text(json.dumps(data, ensure_ascii=False, indent=1))
print(min(x[0] for x in data.values()), max(x[0] for x in data.values()))
