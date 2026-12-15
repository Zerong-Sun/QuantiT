"""Adapt published factor portfolios and local strategy replays to the lab API."""

import argparse
import json
from pathlib import Path

import pandas as pd

from quantit.research.factor_lab import french

ROOT = Path.home() / ".quantit/research/factor_lab"
OUT = ROOT / "results"
EXT = ROOT / "external"
ALPHA = Path.home() / ".quantit/closeloop/experiments/alpha158-2026-10-20-v1"
REGIONS = {"usa": "us", "chn": "cn", "hkg": "hk"}
OSAP = "https://huggingface.co/datasets/OpenSourceAP/CrossSection/resolve/Data-Release-2026.10/"
THEMES = {
    "Earnings quality": "盈利质量",
    "Financial strength": "财务稳健",
    "Fundamental momentum": "基本面动量",
    "Intangibles": "无形资产",
    "Investment": "投资",
    "Issuance": "发行融资",
    "Long-term reversal": "长期反转",
    "Low risk": "低风险",
    "Momentum": "动量",
    "Operating efficiency": "经营效率",
    "Profitability": "盈利能力",
    "Quality": "质量",
    "Seasonality": "季节性",
    "Short-term reversal": "短期反转",
    "Size": "市值规模",
    "Value": "价值",
}
NAMES = dict(
    mom="跳过近月的动量",
    residual="残差动量",
    defensive="低波动与低贝塔",
    reversal="短期反转",
    balanced="趋势、残差与低波组合",
    ridge="岭回归",
    tree="LightGBM",
    blend="岭回归与浅树排名集成",
    tree_no_buffer="LightGBM 无持有缓冲",
    ff3="三因子残差动量",
    cheap="高账面市值比",
    profitable="高营业盈利",
    cheap_profitable="价值与盈利交集",
    SPY="SPY 持有",
)


def download():
    import requests

    EXT.mkdir(parents=True, exist_ok=True)
    urls = {
        "release-SignalDoc.csv": OSAP + "SignalDoc.csv",
        "release-PredictorLSretWide.parquet": OSAP
        + "Portfolios/Full%20Sets%20OP/PredictorLSretWide.parquet",
        "themes.csv": "https://raw.githubusercontent.com/bkelly-lab/jkp-data/main/src/jkp/data/resources/themes/themes.csv",
    }
    for m in REGIONS:
        urls[m + ".parquet"] = (
            f"https://data.jkpfactors.com/public/%5B{m}%5D_%5Ball_factors%5D_%5Bmonthly%5D_%5Bvw_cap%5D.parquet"
        )
    for name, url in urls.items():
        dest = EXT / name
        if not dest.exists():
            response = requests.get(url, timeout=90)
            response.raise_for_status()
            dest.with_suffix(".tmp").write_bytes(response.content)
            dest.with_suffix(".tmp").replace(dest)


def market(venue, returns):
    s = returns.dropna().sort_index().tail(120)
    return dict(
        venue=venue,
        n=len(s),
        asof=str(s.index[-1])[:7],
        ic=None,
        top=[],
        unit="月度多空收益（%）",
        series=[dict(date=str(t)[:7], value=round(float(v), 6)) for t, v in s.items()],
    )


def published():
    docs = pd.read_csv(EXT / "release-SignalDoc.csv").fillna("").set_index("Acronym")
    wide = pd.read_parquet(EXT / "release-PredictorLSretWide.parquet").set_index("date")
    for key, s in wide.items():
        row = docs.loc[key]
        yield dict(
            id="osap_" + key,
            name=f"{key} · {row.LongDescription}",
            group="OpenSourceAP",
            description=f"{row.Authors} ({row.Year}) · {row['Cat.Economic']}",
            formula=row["Detailed Definition"] or row.LongDescription,
            source="OpenSourceAP 2026.10 · 美国学术组合",
            advice="检查原论文样本结束后的表现、卖空约束和换手。",
            markets=[market("us", s)],
        )
    themes = pd.read_csv(EXT / "themes.csv").set_index("characteristic")
    groups = {}
    for code, venue in REGIONS.items():
        panel = pd.read_parquet(EXT / (code + ".parquet"))
        for key, rows in panel.groupby("name"):
            groups.setdefault(key, []).append(
                market(venue, rows.set_index("date").ret * 100)
            )
    for key, markets in groups.items():
        label = themes.loc[key, "theme"] if key in themes.index else "其他"
        yield dict(
            id="jkp_" + key,
            name=key,
            group="JKP · " + THEMES.get(label, str(label)),
            description="跨市场特征排序 · " + str(label),
            formula="按 " + key + " 分组，采用 JKP 已定方向的市值封顶加权多空收益。",
            source="JKP · vw_cap",
            advice="对比三地同一特征的方向和持续性，留意各市场起始月份。",
            markets=markets,
        )
    factors = {}
    for path in sorted(ROOT.glob("*.zip")):
        if not path.name.startswith(("Asia_", "F-F_")):
            continue
        for key, series in french(path).items():
            if key == "RF":
                continue
            label = "MOM" if key.lower() in ("mom", "wml") else key
            factors.setdefault(label, []).append(
                market("apac" if path.name.startswith("Asia") else "us", series * 100)
            )
    for label, markets in factors.items():
        if label == "Mkt-RF":
            for item in markets:
                item["unit"] = "月度市场超额收益（%）"
        yield dict(
            id="ff_" + label,
            name=label,
            group="Fama–French",
            source="Kenneth French Data Library",
            formula=label,
            description="美国与亚太除日本的月度因子收益。",
            markets=markets,
            advice="用于分析组合风格暴露，亚太区域序列不能直接代表港股或 A 股。",
        )


def strategy(key, name, venue, source, description, a, b):
    if not a.index.equals(b.index) or not a.index.is_unique:
        raise ValueError("unaligned comparison: " + key)
    series = [
        dict(
            date=str(t),
            net=row.net,
            base=b.loc[t, "net"],
            stress=row.get("stress"),
            stressBase=b.loc[t].get("stress"),
            turnover=row.get("turnover"),
        )
        for t, row in a.iterrows()
    ]
    gap = (1 + a.net.tail(12)).prod() - (1 + b.net.tail(12)).prod()
    advice = f"末 12 期累计收益差 {gap * 100:+.2f} 个百分点。" + (
        "检查超额是否由少数月份贡献。" if gap > 0 else "近期未跑赢对照，暂保留观察。"
    )
    return dict(
        id=key,
        name=name,
        venue=venue,
        description=description,
        source=source,
        advice=advice,
        series=series,
    )


def daily(path):
    frame = pd.read_csv(path, index_col="date")
    grouped = frame.groupby(frame.index.str[:7])
    return pd.DataFrame(
        dict(
            net=grouped.net_return.apply(lambda x: (1 + x).prod() - 1),
            turnover=grouped.turnover.sum(),
        )
    )


def quality_scores(raw, y, eligible):
    from quantit.research.fundamental_lab import align

    dates = (y.index - 1).to_timestamp("M")
    panel = pd.concat(
        {s: align(raw[s], dates) for s in y if s in raw and not raw[s].empty}, axis=1
    )
    panel.index = y.index
    ranks = []
    for field, sign in (("roe", 1), ("roa", 1), ("debt", -1)):
        values = panel.xs(field, level=1, axis=1).reindex_like(y).where(eligible)
        ranks.append((values * sign).rank(axis=1, pct=True))
    return sum(ranks) / 3


def quality_runs():
    from quantit.research.fundamental_lab import read_inputs
    from quantit.research.factor_lab import local_panel, simulate, COST, features

    raw, _, _ = read_inputs(ROOT, "cn", Path.home() / ".quantit/cn_durable")
    if not raw:
        return
    r, extra, mask, y, can, _ = local_panel(ROOT, "cn")
    y = y.loc["2024":]
    mom = features(r, extra, mask)["mom"].reindex_like(y)
    quality = quality_scores(raw, y, mom.notna())
    momentum = mom.where(quality.notna()).rank(axis=1, pct=True)
    base, _ = simulate(quality, y, can, COST["cn"], broad=True, hold_if_sparse=True)
    for key, name, score in [
        ("quality", "年报质量", quality),
        ("momentum", "同池动量", momentum),
        ("both", "年报质量与动量等权", (quality + momentum) / 2),
    ]:
        net, _ = simulate(score, y, can, COST["cn"], hold_if_sparse=True)
        yield strategy(
            "cn_fund_" + key,
            name,
            "cn",
            "A 股年报与行情交集 · 历史探索",
            f"最多 {quality.count(axis=1).max()} 只。{int((quality.count(axis=1) < 15).sum())} 个月不足 15 只，组合与基准均延续仓位。质量取 ROE、ROA、低负债率等权排名。"
            "前月末可用，次月首开调仓，与同池等权比较。当前名单有幸存偏差，未做行业中性。",
            net,
            base,
        )


def strategies():
    yield from quality_runs()
    data = pd.read_csv(OUT / "monthly.csv", index_col="month")
    etfs = pd.read_csv(OUT / "sector_etfs.csv", index_col="month").rename(
        columns={"strategy": "name"}
    )
    for venue, frame in [*data.groupby("venue"), ("etf", etfs)]:
        for key, a in frame.groupby("name"):
            if key != "equal":
                yield strategy(
                    venue + "_" + key,
                    NAMES[key],
                    venue,
                    "本地首轮月度回放",
                    "按月对比同池等权，含成本。行业组合为理论组合。",
                    a,
                    frame[frame.name == "equal"],
                )
    grid = pd.read_csv(OUT / "independent.csv", index_col="month")
    for key in (
        "cheap",
        "profitable",
        "cheap_profitable",
        "industry_mom",
        "industry_residual",
        "industry_ff3",
    ):
        industry = key.startswith("industry")
        base = "industry_equal" if industry else "grid_equal"
        yield strategy(
            "long_" + key,
            "长样本 · " + NAMES[key.replace("industry_", "")],
            "industry" if industry else "us",
            "Kenneth French Data Library",
            "理论组合与行业等权对比。"
            if industry
            else "25 格等权对照，未扣证券级成本。",
            grid[[key]].rename(columns={key: "net"}),
            grid[[base]].rename(columns={base: "net"}),
        )
    for path in sorted(ALPHA.glob("*-curve.csv")):
        key = path.stem.removesuffix("-curve")
        yield strategy(
            "daily_" + key,
            key,
            "cn",
            "Qlib 本地实验 2026-10-20",
            "日净收益按月复合，对照原实验基准。首尾为不完整月份。",
            daily(path),
            daily(ALPHA / "benchmark.csv"),
        )


def main():
    factors, runs = list(published()), list(strategies())
    projects = []
    for name, repo, desc, count in [
        (
            "OpenSourceAP",
            "OpenSourceAP/CrossSection",
            "美国原论文因子多空组合",
            sum(f["id"].startswith("osap_") for f in factors),
        ),
        (
            "JKP",
            "bkelly-lab/ReplicationCrisis",
            "三地封顶市值加权多空组合",
            sum(f["id"].startswith("jkp_") for f in factors),
        ),
        (
            "LightGBM",
            "lightgbm-org/LightGBM",
            "本地浅树与无缓冲对照",
            sum("LightGBM" in s["name"] for s in runs),
        ),
    ]:
        projects.append(
            dict(
                id=name,
                name=name,
                url="https://github.com/" + repo,
                description=desc,
                status="本地实测" if name == "LightGBM" else "已接入发布数据",
                evidence=f"{count} 条研究记录",
                advice="检查成本与换手。"
                if name == "LightGBM"
                else "用于筛选经济假设，仍需本地多头验证。",
            )
        )
    notes = [
        "学术因子最多展示末 120 个有效月，样本数为月份数。多空收益未计本地执行成本。",
        "固定股票池存在幸存偏差，已查看的历史区间不能作为新的独立验证集。",
    ]
    dest = OUT / "catalog.json"
    dest.with_suffix(".tmp").write_text(
        json.dumps(
            dict(factors=factors, strategies=runs, projects=projects, notes=notes),
            ensure_ascii=False,
            allow_nan=False,
        )
    )
    dest.with_suffix(".tmp").replace(dest)
    print(len(factors), len(runs))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--download", action="store_true")
    if parser.parse_args().download:
        download()
    main()
