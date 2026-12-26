# 研究目录

[项目首页](../README.md) · [当前策略](../docs/STRATEGIES.md) · [各方向验收](../docs/ACCEPTANCE.md) · [数据与调度](../docs/DATA.md)

本目录同时包含研究协议、结果与可执行实验。按方向找入口，评估时把计划、实际结果和对照一起读。带日期的记录保留当日结论。计划文件的内容可能绑定模型版本，修改已有计划会影响复现。

## 美股、波动率期货和风险控制

| 阶段 | 先读什么 | 再看什么 |
|---|---|---|
| 数据 | [股票成分和价格](EQUITY_DATA.md) · [期货合约](FUTURES_DATA.md) | [成分覆盖审计](US_MEMBERSHIP_AUDIT.md) · [扩容与行业约束](NEXT_US.md) |
| 一代 | [建库和研究协议](STRATEGY_LAB.md) | [首次验收与归因](STRATEGY_ACCEPTANCE_20261220.md) · [逐期结果](strategy-ledger-20261220.csv) |
| 二代 | [美股融合](EQUITY_V2.md) · [VX 森林](VX_V2.md) · [跨期价差](VX_SPREAD.md) | [六个前瞻账户及费用](STRATEGY_PAPER.md) |
| 三代 | [总计划](ROUND3_PLAN.md) · [股票计划](EQUITY_V3_PLAN.md) · [期货计划](VX_V3_PLAN.md) | [股票结果](EQUITY_V3.md) · [期货结果](VX_V3.md) · [七项验收](ROUND3_ACCEPTANCE.md) |
| 四代 | [仓位计划](EQUITY_RISK_PLAN.md) · [恢复计划](EQUITY_RECOVERY_PLAN.md) | [总敞口、反弹与危机压力](EQUITY_RISK_ACCEPTANCE.md) |
| 五代 | [系统风险计划](SYSTEM_RISK_PLAN.md) | [预警、恢复、动态预算和跨市场事件](SYSTEM_RISK_ACCEPTANCE.md) |

## 因子、股票池与独立模拟

| 方向 | 入口 | 文件用途 |
|---|---|---|
| 公开因子和本地研究 | [因子库](FACTOR_LAB.md) · [基本面](FUNDAMENTAL_LAB.md) · [挖掘](FACTOR_MINING_20261215.md) · [冻结汇总](factor-lab-20261215/summary.csv) | 学术多空序列、个股重建、训练期筛选及成本对照 |
| 月度前瞻 | [三组跟踪](FOCUS_20261216.md) · [后续实验](NEXT_FOCUS.md) · [港股质量](HK_QUALITY_20261216.md) · [恒指名单](HSI_MEMBERS_20261216.md) | 港美扩容，样本覆盖与 MASTER 对照 |
| 港股多因子与轮证矩阵 | [结论与复跑](hk-matrix/README.md) · [主方案](hk-matrix/PLAN.md) · [港交所迁移](hk-matrix/HKEX_PLAN.md) · [选证实验](hk-matrix/PRICING_PLAN.md) | 4,128 个正股候选和六种轮证选证模型，全部结果保存在独立研究库 |
| 认购十日退出 | [预案](hk-wheel/CALL_FLEX10.md) · [回放和数据说明](hk-wheel/README.md) · [入库与复核](../scripts/hk_call_study.py) | AA 主模拟按新认购信号逐日判断退出，历史对照单独发布，预案、证据摘要见 flex_calls.py 和 hk_call_study.py |
| 港股前瞻观察 | [HK-Matrix-F1 登记](hk-matrix/FORWARD.md) · [采集](../scripts/hk_forward.py) · [只读查询](../quantit/api/hk_matrix.py) | 固定两组正股模型与一组弱势股认沽。保留协议摘要、登记时点和漏采记录，单独建库 |
| 独立多空 | [美股](us-auto/README.md) · [港股 V2 调度](HK_AUTO.md) · [港股 V2 研究](hk-v2/README.md) · [轮证](hk-wheel/README.md) | 这些目录含运行时导入的 Python 文件、名单、冻结参数和回放证据 |
| 港股 V1 | [早期回放](hk-scan-20261217/backtest/README.md) | 仍为 V2 提供规则、分红函数和行情种子。`universe.json` 为原始下载名单，避免依赖已撤下的盘中扫描目录 |
| A 股 | [现用经营韧性策略](cn-durable-pool-2026-10-25/REPORT.md) · [估值版](CN_QUALITY_VALUE.md) · [一年回测](cn-quality-one-year-2026-10-25/REPORT.md) · [波段对照](cn-quality-swing-2026-10-25/) | 历史面板和费用账用于复算。严格可用日与公告日近似分开读 |
| 信号与宏观 | [观察池、趋势账和小时线](HOURLY.md) · [宏观、新闻与 IC](OBSERVATORY_2026-10-20.md) | 截止日期见报告。当前覆盖以本机缓存为准 |
| 研究闭环 | [Alpha101](../closeloop/README.md) · [冻结 Alpha158 实验](TRAINING_2026-10-20.md) | 动态研究账户与历史模型实验分离 |

## 回放、停用与历史审计

- 当前逐日回放的续跑、冻结规则与失败处理见[操作说明](JULY_HISTORY_OPERATIONS.md)。[首次回放](JULY_HISTORY_2026-10-20.md)和[中断恢复](RECOVERY_2026-10-20.md)是不同任务。
- [旧滚动基线](BASELINE.md) → [12 月 15 日复核](STRATEGY_REVIEW_20261215.md) → [退役及模拟清仓](RETIREMENT_20261220.md)。旧基线只保留当时参数和结果，不能用于恢复已删除的执行器。
- [历史评审](REVIEW_2026-10-20.md)、[早期 UI](FRONTEND_REVIEW_2026-10-20.md)、[HTML 报告](../reports/README.md)供追溯。当前导航见[项目首页](../README.md)。
