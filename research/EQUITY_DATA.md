# 美股月频研究库 · 2026-12 冻结版

本地库位于 `~/.quantit/strategy-lab/equity.sqlite3`。2026-12-20 核对了 154 个已结算月、534 个证券代码、63,073 条收益。每月符合条件的股票有 303–494 只，覆盖同期 77,551 个历史标普成分证券月的 81.33%。**这是可得历史成分的子集，仍有幸存偏差。** 同池等权基准使用完全相同的可选集合，按月再平衡。

|数据范围|实际核对结果|
|---|---|
|行情与预热|2011-01 至 2026-12-01，530 份 Yahoo 和 10 份新浪档案共 2,023,827 行|
|已结算|2014-01-31 至 2026-10-30 的月末信号，最晚在 2026-12-01 首开结算|
|未结算|2026-11-30 信号 495 只，入场日为 12-01，下一首开预计 2027-01-04，收益为空|
|重建|独立临时目录复用原始缓存，五张表双向 SQL EXCEPT 均为零差异，SQLite quick_check 通过|

最后一期在入场日之后才生成，属于历史回放。没有下单或补记前瞻结果。

## 复跑

使用仓库内 Python 3.11 研究环境，需安装 exchange-calendars 4.x、pandas、numpy、pyarrow、requests 和旧研究模块依赖的 scikit-learn、lightgbm。首次抓取已退市证券还需 AKShare 和 py-mini-racer。

```sh
.venv311/bin/python -m quantit.research.equity_data --fetch
.venv311/bin/python -m quantit.research.equity_data
.venv311/bin/python -m quantit.research.equity_data --cross-check
.venv311/bin/python -m pytest -q tests/test_equity_data.py tests/test_expand_us_research.py tests/test_audit_us_membership.py
```

第一行补取缺失原始文件，第二行只从本机重建，均在检查完成后原子替换数据库。第三行需有[旧版扩容面板](NEXT_US.md)，只输出校对结果。可用 `--db` 指定另一数据库路径，同级目录下的 `us-bars/` 存放逐股压缩 JSON。历史成分、Kenneth French 的因子档案及现金退出旧代码沿用 `~/.quantit/research/factor_lab/`。公开源会更新，复现本版应保留整套缓存。后续月份需更新成分审计、公司行动和日历截点再建新版本。

- `panel` 保存信号日、证券、行业、19 列原始特征、入场与结算日、复权价、毛收益和现金退出标记。训练只用 `load_panel()`，并要求收益结算日在本次预测日之前。`load_latest()` 返回未结算截面。
- `membership` 保留全量历史成分、观察日期和映射。无法映射的也计入分母。`sources` 保存纳入行情来源、起止日、行数和 SHA-256 摘要。`factors` 保存公开风格收益小数值。`acquisitions` 保存现金收购。
- 已按 [历史成分审计](US_MEMBERSHIP_AUDIT.md) 校验来源版本及散列。取不晚于信号日的最后一份名单。FB、SQ、UTX 映射至 META、XYZ、RTX。旧 DELL 与重上市证券隔离。约束为信号日成交额为正、最近 21 个交易日成交额中位数至少 200 万美元、全部特征有值。行业是静态分类，仅供归因。
- 采用 XNYS 日历。信号在月末交易日收盘后形成，次月首开到再下一月首开计毛收益。若已选集合中有缺失开盘，建库失败，避免通过下一期行情挑选股票。现金收购在退出月单独折算，末期不提前填收益。成本和换手见[研究协议](STRATEGY_LAB.md)。

## 19 个可重算特征

|类别|计算|
|---|---|
|趋势 4 项|前月末复权收盘相对 12 或 6 个月前月末的涨幅，当前收盘除以近 252 日最高收盘，近 126 日上涨日占比|
|路径和风险 5 项|近 63 日日内和隔夜对数收益分别求和，日收益样本标准差和负收益均方根，近 21 日最大单日涨幅|
|流动性 3 项|近 21 日成交额中位数的自然对数，21 日与 126 日中位数之比，近 63 日日收益绝对值除以百万美元成交额的均值，后者参考 [Amihud](https://www.cis.upenn.edu/~mkearns/finread/amihud.pdf)|
|公开风格与残差 7 项|用 [Fama–French 五因子](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/f-f_5_factors_2x3.html) 与[动量](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/det_mom_factor.html) 拟合个股月超额收益，保留六个暴露系数和最后六个月残差均值除以标准差|

回归含截距，要求连续 24 个月，最后一项观测截止信号月之前第三个月末，预留至少 75 天。风格暴露衡量股价与因子历史共变，不代表公司报表数值。数据采用本次下载的历史版本，发布时滞不能消除历史修订。测试覆盖篡改未来行情和未发布因子后历史信号保持不变。

## 价格和公司行动

主源为 [Yahoo 历史日线](https://finance.yahoo.com/quote/AAPL/history/)，复权开盘用当日开盘乘以复权收盘与收盘之比，成交额用未作分红调整的收盘乘以成交量。该方法近似分红再投资，成交价和现金到账有误差。7 个代码在整份快照中隔离。CMA 缺可靠币种，AVB、EQR、QRVO、AES、TECH 仅剩单日记录，DHR 在 2016-07-05 的调整存在争议。CERN 只用 2013-07-01 起的行情，避免早段重复拆分。整档隔离及旧代码缺失会影响样本，不可外推到完整指数。

对照旧新浪日线的 60,534 个可匹配股票月中，60,375 个毛收益差距小于 1 个百分点，48 个差距至少 10 个百分点。例如 EW 从 2020-05-01 到 06-01，旧源为 +215.21%，主源为 +5.07%。逐项分歧保存在 `~/.quantit/strategy-lab/equity.differences.csv`，门槛为 1 个百分点。分歧未逐案解决，模型始终使用同一主源，未按回报高低切换价格。

以下 10 个现金收购沿用新浪历史报价及现金偏移复权，向前核对末次报价不早于生效日前 6 天，价格偏差小于 5%。结算时按每股现金对价换算到收益序列，假设下次首开前可用。不计税、汇兑或利息。链接为美国证券交易委员会归档。

|代码|生效日|美元/股|
|---|---|---:|
|[TIF](https://www.sec.gov/Archives/edgar/data/98246/000087666121000016/ruleprovisionnotice.htm)|2021-01-07|131.50|
|[VAR](https://www.sec.gov/Archives/edgar/data/203527/000087666121000554/ruleprovisionnotice.htm)|2021-04-15|177.50|
|[CERN](https://www.sec.gov/Archives/edgar/data/804753/000119312522169841/d223229d8k.htm)|2022-06-08|95.00|
|[CTXS](https://www.sec.gov/Archives/edgar/data/877890/000119312522256805/d393433d8k.htm)|2022-09-30|104.00|
|[NLSN](https://www.sec.gov/Archives/edgar/data/1492633/000119312522260583/d407513dex991.htm)|2022-10-11|28.00|
|[TWTR](https://www.sec.gov/Archives/edgar/data/1418091/000119312522272772/d411753d8k.htm)|2022-10-27|54.20|
|[ATVI](https://www.sec.gov/Archives/edgar/data/718877/000110465923108985/tm2328253d1_8k.htm)|2023-10-13|95.00|
|[CTLT](https://www.sec.gov/Archives/edgar/data/876661/000087666124001185/ruleprovisionnotice.htm)|2024-12-18|63.50|
|[JNPR](https://www.sec.gov/Archives/edgar/data/1645590/000114036125034206/ef20055124_ex99-3.htm)|2025-07-02|40.00|
|[K](https://www.sec.gov/Archives/edgar/data/55067/000087666125000958/ruleprovisionnotice.htm)|2025-12-11|83.50|
