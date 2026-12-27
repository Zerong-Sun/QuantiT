# 因子研究室 · 2026-12-15

在策略研究中打开[因子研究室](http://127.0.0.1:8000/factor-lab)。可按市场、类别、名称和公式检索，切换区间、净值、回撤、月收益和成本情景。各策略按自己的同池基准评估。项目页标明接入途径，因子页显示可用的时序、分组和截面。不同来源的样本数分别指股票数或有效月数。目录支持多选后进入对比视图：策略按已有月度序列计算累计收益、超额和月末最大回撤，因子按已公布 Rank IC 对照；没有的字段显示为空，不补造指标。

## 实施顺序

1. 已将[首轮](factor-lab-20261215/README.md)回放、行业 ETF、长期分组与历史模型整理为只读目录。七个模块独立落盘，浏览时不拉行情、不训练、不下单。
2. 已导入学术组合并做[低相关筛选和影子记录](FACTOR_MINING_20261215.md)。冻结三个研究组合的首期目标。首期 12 月为事后重建，未计作前瞻业绩。
3. 已建立[年报因子库与 Alpha158 复核](FUNDAMENTAL_LAB.md)，做 A 股质量、动量与混合对照。美股年报的有效 IC 月份不足，港股缺公告日，均暂缓可交易回测。
4. 已用 CPU 试跑 MASTER 和最小方差优化。尚未申请外部算力。下一步先取得逐期成分、退市收益、公告原始版本与行业，再扩股票池。用相同证券和月份比较行业中性、单股贡献、成本和不同种子。当前固定名单和已看过的评估期会高估可推广性。
5. 后续每月核对最新开盘价、复权、停牌和退市，追加研究决策。至少 12 次新月度调仓后再评估，不预填未来月份。未配置自动交易或定时任务。

## 数据与算法

共 718 条因子记录，多个窗口和跨库定义可能重复。66 条回放包含市场版本、基准对照与影子历史。

- [OpenSourceAP](https://github.com/OpenSourceAP/CrossSection) 取 2026.10 发布版 212 条美国多空序列与定义，收益已经是百分数。[JKP](https://jkpfactors.com/data) 取 153 个特征在美、港、A 的可用月度 vw_cap 组合，原始小数乘 100。两库截至 2025-12，均展示末 120 个有效月。另有 6 个 [French](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html) 因子。仅在本机按各来源授权研究，未上传数据集。
- [Qlib](https://github.com/microsoft/qlib) 的 158 项存档特征用 [Alphalens](https://github.com/stefan-jansen/alphalens-reloaded) 复核末期秩相关。另有 152 个量价候选与 37 个基本面指标。首轮包含 [LightGBM](https://github.com/lightgbm-org/LightGBM) 与岭回归。存档日收益按月复合，首尾月份可能不完整。
- [MASTER](https://github.com/SJTU-DMTai/MASTER) 用原架构和自定义月频训练，6 个月序列，14 个量价特征和市场平均收益、离散度、上涨占比。隐藏宽度 32，时间和截面注意力各两头，历史缺失用中性零，当前特征不全不入选。训练 2017-01 至 2023-11，隔离 12 月，固定种子 42，4 轮。未复现原论文的日频实验。
- [PyPortfolioOpt](https://github.com/PyPortfolio/PyPortfolioOpt) 在 24 只美股上以收缩协方差优化。年化波动 10.04% 对等权 10.12%，最大回撤 −4.01% 对 −5.59%。降低回撤伴随收益下降。

## 历史检验

2024-01 起按各自有效池比较，复合年化净收益以月收益连乘计算，成本为模型假设。美股截至 2026-10，港股和 A 股截至 2026-11。不同模型的合格股范围不同。

|回放|策略|等权|双倍成本策略|双倍成本等权|
|---|---:|---:|---:|---:|
|低相关筛选 · 美股|45.52%|24.80%|44.86%|24.59%|
|低相关筛选 · 港股|23.04%|15.49%|22.14%|15.03%|
|低相关筛选 · A 股|15.91%|13.28%|14.54%|12.95%|
|MASTER · 美股|10.39%|25.24%|9.82%|25.03%|
|MASTER · 港股|24.63%|15.65%|23.52%|15.12%|
|MASTER · A 股|13.41%|13.74%|12.62%|13.41%|
|美股最小方差|16.03%|18.80%|15.73%|18.65%|
|A 股年报质量|0.86%|11.42%|0.12%|10.56%|
|同池动量|4.03%|11.42%|2.89%|10.56%|
|质量与动量各半|−2.18%|11.42%|−3.22%|10.56%|

年报实验最多 65 只。上月末按已知年报计算 ROE、ROA 与低负债率等权排名。要求三者和动量同时有效。8 个月未满 15 只，所有组均延续漂移后权重，不虚构调仓或补零。行业差异、披露延迟与选择偏差尚未剔除。

## 本地复现

先按首轮文档准备行情、复权、行业、ETF 与月度 CSV，另需原项目的 A 股财报快照和 Qlib 存档。研究根目录为 `~/.quantit/research/factor_lab`。在仓库根目录执行，缺少单独模块时界面仍能读取其余快照。

```sh
D="$HOME/.quantit/research/factor_lab/external"
mkdir -p "$D"
.venv/bin/python -m scripts.build_fundamental_lab
.venv/bin/python -m scripts.mine_factors
.venv/bin/python -m scripts.shadow_factor_books --month 2026-12
.venv/bin/python -m scripts.build_research_catalog --download
.venv311/bin/python -m scripts.analyze_alpha158
PYTHONPATH="$D/python:." .venv311/bin/python -m scripts.optimize_lab
.venv/bin/python -m scripts.run_master_lab
```

首次安装可在独立 Python 3.11 环境安装 PyPortfolioOpt 1.6.0、cvxpy、Qlib 0.9.7、alphalens-reloaded 0.4.6。MASTER 使用另一个装有 torch 2.2.2、numpy 1.26.4、pandas 2.2.3 的解释器，通过 MASTER_PYTHON 指定，默认使用本机 .venv311 与隔离的 external/torchdeps 和 external/python。将上游 master.py、base_model.py、LICENSE 置于 external，脚本导入前校验两个源码文件的 SHA-256。使用已缓存的学术数据可省略 --download。

通过 `GET /api/v1/factor-lab` 读取 results 下七个 JSON，支持 gzip 和 ETag。更新快照后刷新页面生效。运行 `.venv/bin/python -m pytest tests -q -rs`，在 web 目录运行 `npm run build`、`node tests/factor-lab.mjs` 与 `node tests/workbench.mjs`。浏览器验收需要已启动的本地服务和真实快照。
