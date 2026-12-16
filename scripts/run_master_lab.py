"""Run the upstream MASTER architecture in an isolated interpreter on monthly stocks."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np
import pandas as pd

ROOT = Path.home() / ".quantit/research/factor_lab"
EXT = ROOT / "external"
HASHES = {
    "master.py": "e5e798952c9636c8c43fc91cff51a6dbbebc009b99d16a1ae090be32d0744fe4",
    "base_model.py": "116322431b83194234390a5929cd98883afb8fac2b1eaffb3d01556b9f5d691a",
}


def train(path):
    for name, expected in HASHES.items():
        if hashlib.sha256((EXT / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Unverified MASTER source: {name}")
    sys.path.insert(0, str(EXT))
    from master import MASTER
    import torch

    data = np.load(path)
    torch.manual_seed(int(data["seed"]) if "seed" in data else 42)
    torch.set_num_threads(2)
    x, target, dates = data["x"], data["target"], data["dates"]
    start = str(data["start"]) if "start" in data else "2017-01"
    n = x.shape[-1] - 3
    model = MASTER(n, 32, 2, 2, 0.1, 0.1, n, n + 3, 1.0)
    opt = torch.optim.Adam(model.parameters(), lr=0.001)
    scores = np.full_like(target, np.nan)
    batches = []
    for i in range(5, len(x)):
        valid = np.isfinite(x[i]).all(axis=1)
        if valid.sum() < 15:
            continue
        seq = np.nan_to_num(x[i - 5 : i + 1, valid].transpose(1, 0, 2))
        batches.append((i, valid, torch.tensor(seq, dtype=torch.float32)))
    for _ in range(4):
        for i, valid, seq in batches:
            if not start <= dates[i] <= "2023-11":
                continue
            y = torch.tensor(target[i, valid], dtype=torch.float32)
            ok = y.isfinite()
            if ok.sum() < 15:
                continue
            opt.zero_grad()
            loss = (model(seq)[ok] - y[ok]).square().mean()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
    model.eval()
    with torch.no_grad():
        for i, valid, seq in batches:
            if dates[i] >= "2024-01":
                scores[i, valid] = model(seq).numpy()
    np.save(path + ".npy", scores)


def market_inputs(r, lag):
    """Keep the original missing-as-down breadth only for archived reproductions."""
    if lag is None:
        return [state.shift() for state in (r.mean(axis=1), r.std(axis=1), (r > 0).mean(axis=1))]
    if lag == 0:
        return [pd.Series(0., index=r.index)] * 3
    if not isinstance(lag, int) or lag < 1:
        raise ValueError("Market input lag must be a positive integer or zero for a constant gate")
    breadth = r.gt(0).astype(float).where(r.notna()).mean(axis=1)
    return [state.shift(lag) for state in (r.mean(axis=1), r.std(axis=1), breadth)]


def predict(r, extra, mask, y, seed=42, *, start="2017-01", lag=None):
    from quantit.research.factor_lab import features

    values = list(features(r, extra, mask).values())
    for state in market_inputs(r, lag):
        values.append(pd.DataFrame({s: state for s in r}))
    x = np.stack([v.reindex_like(y).to_numpy() for v in values], axis=-1)
    target = y.where(np.isfinite(x).all(axis=-1)).rank(axis=1, pct=True) - 0.5
    with tempfile.TemporaryDirectory() as folder:
        path = str(Path(folder) / "inputs.npz")
        np.savez(
            path,
            seed=seed,
            start=start,
            x=x,
            target=target.values,
            dates=np.array(list(map(str, y.index))),
        )
        env = dict(
            os.environ,
            PYTHONPATH=os.pathsep.join(map(str, [EXT / "torchdeps", EXT / "python"])),
        )
        subprocess.run(
            [os.getenv("MASTER_PYTHON", ".venv311/bin/python"), __file__, path],
            check=True,
            env=env,
        )
        score = pd.DataFrame(np.load(path + ".npy"), index=y.index, columns=y.columns)
    return score


def run():
    from quantit.research.factor_lab import local_panel, simulate, COST

    strategies = []
    for venue in ("us", "cn", "hk"):
        r, extra, mask, y, can, _ = local_panel(ROOT, venue)
        score = predict(r, extra, mask, y)
        y = y.loc["2024":]
        net, _ = simulate(score, y, can, COST[venue])
        base, _ = simulate(score, y, can, COST[venue], broad=True)
        series = [
            dict(
                date=str(t),
                net=row.net,
                stress=row.stress,
                turnover=row.turnover,
                base=base.loc[t, "net"],
                stressBase=base.loc[t, "stress"],
            )
            for t, row in net.iterrows()
        ]
        print(
            venue, len(series), (1 + net.net).prod(), (1 + base.net).prod(), flush=True
        )
        strategies.append(
            dict(
                id="master_" + venue,
                name="MASTER · 月频注意力",
                venue=venue,
                description="6 个月量价序列和市场状态门控，预测下月收益排名。基准为同池等权。",
                advice="检验不同随机种子和行业暴露，再考虑扩大训练。固定股票池存在幸存偏差。",
                source="MASTER 原版架构 · 本地月频改编 · 训练截至 2023-11",
                series=series,
            )
        )
    project = dict(
        id="master",
        name="MASTER",
        url="https://github.com/SJTU-DMTai/MASTER",
        status="本地 CPU 实测",
        description="用时间与股票间注意力学习相对收益。",
        evidence="三地分别训练 4 轮，留空 2023-12，2024 年起回放。输入与原论文不同。",
        advice="先验证相对简单模型的增量，再投入 GPU。",
    )
    dest = ROOT / "results/model_eval.json"
    dest.with_suffix(".tmp").write_text(
        json.dumps(dict(strategies=strategies, projects=[project]), allow_nan=False)
    )
    dest.with_suffix(".tmp").replace(dest)


if __name__ == "__main__":
    train(sys.argv[1]) if len(sys.argv) > 1 else run()
