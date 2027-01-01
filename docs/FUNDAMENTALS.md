# 基本面与估值研究

[返回项目](../README.md) · [特殊情形](../README.md) · [因子研究室](../research/FACTOR_LAB.md)

工作台[基本面估值](http://127.0.0.1:8000/fundamentals)只读展示美股最新官方申报、三张报表、现金流折现和勾稽结果。它不写模拟账户，不改晋级参数，也不进入回测门槛。

## 用法

```sh
python -m pip install -e '.[fundamentals]'
export SEC_EDGAR_USER_AGENT='Your Name your@email'
quantit fundamentals refresh --ticker AAPL
quantit fundamentals show --ticker AAPL
quantit fundamentals export --ticker AAPL --output /tmp/AAPL_valuation.xlsx
```

缺少 `SEC_EDGAR_USER_AGENT` 时拒绝请求 EDGAR，并保持空库，不补造报表。未安装 `edgartools` 时，只要身份字符串存在，仍可用 `data.sec.gov` 的 companyfacts 与 submissions 读取 10-K/10-Q 年度事实，以及最近 13F、Form 4 的申报身份和链接。

结果写在 `~/.quantit/fundamentals/fundamentals.sqlite3`，可用 `QUANTIT_FUNDAMENTALS_DB` 重定向。导出目录默认 `~/.quantit/fundamentals/exports`。

`GET /api/v1/fundamentals` 与 `GET /api/v1/fundamentals/{ticker}` 只读本地库。`POST /api/v1/fundamentals/refresh?ticker=` 才会联网。工作簿下载：`GET /api/v1/fundamentals/{ticker}/workbook`。

## 工作簿

历史原始科目是输入。毛利、EBIT、资产负债合计、现金流勾稽、预测、WACC、终值、隐含价格和敏感性表都是公式。假设单元格可改。一致预期没有免费来源时留空，并写明未取得。不调用 FactSet、LSEG、S&P 或 Daloopa。

审计检查公式错误、断链、资产负债表平衡和现金勾稽。历史数字来自申报，缺项保持为空。

## 五个外部仓库分别怎么用

| 仓库 | 接入 | 明确不做 |
|---|---|---|
| Anthropic financial-services | 改编 earnings-analysis、dcf-model、3-statement-model、audit-xls 的方法，并保留署名 | 不整包装 112 个技能，不装付费终端插件 |
| goldmansachs/gs-quant | 不作为依赖。衍生品继续用本机 `quantit greeks` 与 `quantit.research.derivatives` | 不调用高盛行情或机构接口 |
| HKUDS/Vibe-Trading | 在估值页放只读正反清单，并指向已有因子研究室 | 不搬 478 因子库，不接券商，不替换本机回测，不放宽门槛 |
| dgunning/edgartools | 可选依赖，扩展到最新 10-K/10-Q 报表与 13F/Form 4 身份 | 不改特殊情形扫描器的硬条件 |
| akfamily/akshare | 可选观察 A 股/港股报表摘要 | 不作为核心依赖，不进入美股 DCF |

## 与现有模块

特殊情形雷达共用 SEC 身份字符串和“失败不补造”原则。因子目录仍以因子研究室为准。交易台公司资料卡继续提供简介，本页提供申报级报表。A 股/港股只作观察：`quantit fundamentals observe --market CN --symbol 600519`。
