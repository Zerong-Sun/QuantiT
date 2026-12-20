# 恒指历史成分与本地港股交集

使用[恒生指数公司季度检讨公告](https://www.hsi.com.hk/eng/newsroom/press-releases)中 Appendix 1 的调整前后权重表。共核验 24 份，覆盖[2021 年 3 月 15 日生效的 55 股](https://www.hsi.com.hk/content/dam/wpb/hsil/en_hk/press_releases/content/20210226T000000.pdf)至[2026 年 12 月 7 日生效的 95 股](https://www.hsi.com.hk/content/dam/wpb/hsil/en_hk/press_releases/content/20261120T174500.pdf)。逐期核对公告总数和相邻两份名单，遇到差异立即停止。唯一需要单独处理的中途变动是[恒生银行私有化剔除](https://origin-www.hsi.com.hk/static/uploads/contents/en/news/indexChgNotice/20251230T170000.pdf)，2026 年 1 月 15 日起剔除 0011.HK，并由下一季检讨表核对。该证券不在本地池，未模拟清算。剔除日与[计划撤销上市日](https://www.hsbc.com/-/files/hsbc/investors/results-and-announcements/stock-exchange-announcements/2026/jan/sea-260108-e-joint-announcement-privatisation-of-hang-seng-bank.pdf)不同。

每行代表持有月，只允许使用上月末已生效的名单。2021 年 6 月加入的 1211.HK 在 7 月首次进入，2021 年 9 月剔除的 3328.HK 从 10 月移出。最后一份检讨用于核验衔接，2026 年 12 月持有月的依据为[9 月 7 日生效名单](https://www.hsi.com.hk/content/dam/wpb/hsil/en_hk/press_releases/content/20260821T174500.pdf)。窗口以外的月份保持未知，禁止用零填补、回填或无限向后延用。2026 年 12 月尚无下月开盘价，不能报告完整月收益。

69 个持有月覆盖 2021 年 4 月至 2026 年 12 月。57 只本地股票中有 43 只至少入选一次，每月交集 25 至 42 只。按股票月计交集为 2,430 / 5,371，约 45.2%。缺少 59 只不同历史成分股，含已退市证券。历史交集核验能减少当前成分回填偏差，仍保留本地股票池的选样和幸存者偏差。不能声称完整复现恒生指数。比较策略时需在同月交集内重排并算等权基准。首日正开盘价和日成交量仅用于事后核查行情完整性，日成交量不应进入当日开盘决策。

## 复现

在项目根目录使用带 PyMuPDF、pandas、requests 和 parquet 支持的环境运行下列命令。

```sh
.venv311/bin/python -m scripts.hsi_members
.venv311/bin/python -m unittest discover -s tests -p test_hsi_members.py
```

默认读取 ~/.quantit/research/factor_lab/manifest.json 及日线文件。validation/hsi 缓存官方公告，validation/hk_members.csv 保存月份与本地代码的 0/1 宽表，validation/hk_members_audit.json 列出源链接、文件摘要、每次增删、月度未覆盖代码及开盘缺口。历史文件缺失时重新下载，已有缓存可离线重跑。无 PDF 缓存时跳过本地档案集成测试。

本次 57 只日线中 44 只截至 2026 年 12 月 15 日，另外 13 只截至 12 月 14 日。月初交集无开盘缺口，至 2026 年 11 月的完整持有月也无下月首日开盘缺口。不可将月初数据齐全解读成最新日线齐全。
