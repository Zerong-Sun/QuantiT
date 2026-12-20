# CFE 标准月 VX 数据与换月

用 [Cboe 历史行情](https://www.cboe.com/markets/us/futures/market-statistics/historical-data/futures) 的 [VX 目录](https://www-api.cboe.com/us/futures/market_statistics/historical_data/product/list/VX/) 逐月下载，筛选 VX、M，排除周合约和迷你合约。每个到期日对应一份 CSV，例如 [2018 年 2 月](https://cdn.cboe.com/data/us/futures/market_statistics/historical_data/VX/VX_2018-02-14.csv)。在仓库根目录运行以下命令。

```sh
.venv311/bin/python -m quantit.research.futures_data
.venv311/bin/python -m quantit.research.futures_data --offline
.venv311/bin/python -m quantit.research.vx_spread
```

首条命令更新目录、在市合约和[全市场成交量日历](https://cdn.cboe.com/data/us/futures/market_statistics/historical_data/cfevoloi.csv)，已到期文件默认复用。要同步历史修订加 `--refresh-all`。第二条从本地 `~/.quantit/strategy-lab/vx/` 重建，第三条检验[跨期策略](VX_SPREAD.md)。数据库 `~/.quantit/strategy-lab/futures.sqlite3` 含逐合约 quotes、日曲线 curve、带下载链接和 SHA-256 的 sources、摘要 metadata。原始文件仅在本地保存，下一轮刷新会替换，需冻结时应一起备份目录与数据库。

## 校对结果

2026-12-20 读取 176 个合约的 31,408 条记录，2013-05-20 至 2026-12-18 共 3,420 个结算日，换月 163 次。原始 852 条结算价为零，主要是 2013 年早期占位，均未进入曲线。逐笔检查合约年月、日期顺序、有限正结算和换月两腿成交量。以全市场 VX 有量日期核对，允许逐合约数据比汇总文件多最后一天。缺失合约、日期断档或快照倒退时中止更新，保留旧库。

- 2015-04-03 特殊交易归属 4 月 6 日，按 [CFE 当年规则](https://cdn.cboe.com/resources/regulation/rule_filings/approved/2015/SR-CFE-2015-005.pdf) 排除重复结算。2018-12-05、2025-01-09 保留期货结算，外部指标需按可得时间向后匹配。
- 2017-10-25、10-27、11-03、12-15 的 Change 与连续结算差不符，标记 change_mismatch，仅用 Settle 计算。2013 年起回看包含这四个待核记录。此次[交易所日结算表](https://www.cboe.com/markets/us/futures/market-statistics/settlement/futures/daily/) 与 2026-12-18 前三月数据一致，分别为 19.6035、20.4094、20.8978。
- [VX 合约说明](https://www.cboe.com/tradable_products/vix/vix_futures/specifications)列明每点 1,000 美元。距到期不超过 7 个自然日的首个结算日换月，先以昨日合约在今日的结算价 exit_settle 计收益，再以新合约的 settle 建仓。例子为 2018-02-07，旧合约从 23.875 到 23.425，收益 −1.88%，新合约 19.875 是下一段的起点。2018-02-05 近月单日上涨 112.64%，空头可能穿仓。
- `load_vx()` 的 ret 是截至当日的同合约结算收益，不含交易费用。收盘后信号最早次日结算模拟成交，随后一个交易日才确认首笔持有收益。月间价差、保证金与结算现金流须按实际持有张数另算。结算价格成交是假设，交易所历史文件可能事后修订，无法据此证明可实盘复现。
