# QuantiT

美股、港股、A 股与美国波动率期货的本地量化研究工作台。用同一套界面查看行情、比较策略、核对模拟成交和追溯研究数据。项目不连接实盘券商。

**当前状态** · 2026-12-26 [港股多因子与轮证矩阵](research/hk-matrix/README.md)完成。4,128 个正股候选中冻结 4 组，无一通过全部门槛，轮证选证也未晋级。研究库独立于账户。

[港股前瞻跟踪](http://127.0.0.1:8000/hk-auto?view=forward)独立登记 IC 多因子选股、基本面与低风险组合、弱势股认沽。按[锁定规则](research/hk-matrix/FORWARD.md)从 2026-12-28 起观察，漏日不补，历史回测另见[交互报告](http://127.0.0.1:8000/api/v1/hk-matrix/report)。仅记录信号与到期结果，不下单、不增加杠杆。

2026-12-21 既有模型复核。美股第三轮选股通过 6/7 项，第四、五轮风控降低回撤但未达到升级条件，VX 第三轮通过 2/7 项。现有模拟账户继续独立观察。实际更新日期按库和市场区分。

| 想做什么 | 先看哪里 |
|---|---|
| 快速了解哪些在跑、哪些已撤下 | [策略与账户索引](docs/STRATEGIES.md) |
| 查看各方向的结果、失败原因与验收命令 | [验收总表](docs/ACCEPTANCE.md) |
| 找数据、判断过期、同步或恢复 | [数据库与运行手册](docs/DATA.md) |
| 按模型或市场找原始方案、证据与复跑方法 | [研究目录](research/README.md) |
| 开发、修改、接手现有任务 | [AGENTS.md](AGENTS.md) |

## 第一次启动

从仓库根目录执行。推荐 Python 3.11、Node.js 22 和 npm。以下命令暂停本次 API 进程的后台模拟、模型循环和自动采集。首次启动仍会初始化本机模拟账户，按需查看行情可能联网。已有常驻服务时直接打开[本机工作台](http://127.0.0.1:8000/)，避免启动第二个写入进程。

```sh
python3.11 -m venv .venv311
source .venv311/bin/activate
python -m pip install -c constraints-py311.txt -e '.[paper,strategy-lab,hk-auto]' pytest
(cd web && npm ci && npm run build)
QUANTIT_RUNNER=0 QUANTIT_CLOSELOOP=0 QUANTIT_OBSERVATORY=0 QUANTIT_WATCHLIST=0 QUANTIT_NEWS_POLICY=0 quantit serve --no-open
```

在另一终端执行 `curl -fsS http://127.0.0.1:8000/api/health`，应收到 `{"status":"ok"}`。开发前端可在 `web/` 执行 `npm run dev`，默认代理至 8000 端口。请通过 HTTP 打开页面。

新克隆包含代码、说明和部分冻结证据。`~/.quantit/` 下的个人账本、缓存和模型不随 Git 分发。缺本地快照时部分页面会显示未发布。按[数据准备顺序](docs/DATA.md)恢复所需模块。只运行离线单测可先执行 `python -m pytest tests/test_project_status.py -q`。

## 工作台地图

[运行总览](http://127.0.0.1:8000/)顶部显示独立模拟快照，下方是交易台调度。看港股先选[正股做多](http://127.0.0.1:8000/hk-auto?side=long)、[认购证](http://127.0.0.1:8000/hk-auto?view=wheel&side=call)或[认沽证](http://127.0.0.1:8000/hk-auto?view=wheel&side=put)。先核对香港时间和计划，再读分数或筛选原因。V2 按分数排序，市场过滤会排除高分候选。轮证 AA 只说明正股达标，收盘另筛合约。12 月 28 日起，新认购按[十日窗口](research/hk-wheel/CALL_FLEX10.md)逐日判断退出，旧计划与 AA 认沽沿用三日规则。

| 分区 | 页面 |
|---|---|
| 组合监控 | [总览](http://127.0.0.1:8000/overview) · [自动与提醒](http://127.0.0.1:8000/runtime) · [资产组合](http://127.0.0.1:8000/portfolio) · [逐日回放](http://127.0.0.1:8000/history) · [数据覆盖](http://127.0.0.1:8000/coverage) |
| 市场观察 | [观察股单](http://127.0.0.1:8000/watchlist) · [指数](http://127.0.0.1:8000/indices) · [宏观与新闻](http://127.0.0.1:8000/observatory) |
| 模拟交易 | [交易台](http://127.0.0.1:8000/desk)（含新闻与政策） · [策略模拟](http://127.0.0.1:8000/strategy-paper) · [港股正股与轮证](http://127.0.0.1:8000/hk-auto) · [美股多空](http://127.0.0.1:8000/us-auto) |
| 策略研究 | [因子](http://127.0.0.1:8000/factor-lab) · [美股](http://127.0.0.1:8000/equity-lab) · [仓位](http://127.0.0.1:8000/equity-risk) · [系统风险](http://127.0.0.1:8000/system-risk) · [期货](http://127.0.0.1:8000/futures) · [第三轮](http://127.0.0.1:8000/round3) · [策略库](http://127.0.0.1:8000/library) · [模型闭环](http://127.0.0.1:8000/research) · [趋势比较](http://127.0.0.1:8000/compare) · [特殊情形](http://127.0.0.1:8000/special-situations) · [基本面估值](http://127.0.0.1:8000/fundamentals) |

读图时先看账户和时间。交易台按延迟行情模拟撮合，逐日回放按上一收盘信号和下一开盘重建，策略模拟将开户后的前瞻账和历史复核分开展示。不同币种、起点和成交口径的净值不能直接相加。

## 代码目录

| 位置 | 负责内容 |
|---|---|
| [quantit/data](quantit/data/) · [markets](quantit/markets/) · [observatory](quantit/observatory/) · [news_policy](quantit/news_policy/) · [special_situations](quantit/special_situations/) · [fundamentals](quantit/fundamentals/) | 价格与公司行动、市场规则、宏观与新闻缓存、新闻政策库、特殊情形雷达、基本面估值 |
| [features](quantit/features/) · [strategy](quantit/strategy/) · [policy](quantit/policy/) | 特征、策略规则、政策日历 |
| [engine](quantit/engine/) · [analysis](quantit/analysis/) · [research](quantit/research/) | 回测撮合、绩效、滚动训练和研究发布 |
| [paper](quantit/paper/) · [api](quantit/api/) · [web/src](web/src/) | 账户和历史、FastAPI、React 页面 |
| [closeloop](closeloop/) · [scripts](scripts/) | 独立模型实验、数据构建与常驻任务 |
| [tests](tests/) · [web/tests](web/tests/) | 离线回归、浏览器验收 |
| [research](research/) · [reports](reports/README.md) · [knowledge_base](knowledge_base/README.md) | 研究证据与部分独立策略代码、历史报告、理论资料 |

[Python 3.11 约束](constraints-py311.txt)记录这次验收的关键版本，不包含全部传递依赖。可选依赖 `.[dev]` 含 Jupyter 和覆盖率工具，`.[ml]` 用于 LightGBM、Torch 等模型，`.[closeloop]` 用于 Qlib 等扩展，`.[research-tools]` 提供 D-Tale、Memray 与可选 `edgartools`，`.[special-situations]` 单独安装 SEC 扫描库。`.[fundamentals]` 安装报表读取与公式工作簿所需的 `edgartools` 和 `openpyxl`。特殊情形雷达只读观察零股要约、并购交割和被迫抛售，不进入策略参数。[基本面估值](docs/FUNDAMENTALS.md)读取最新官方 10-K/10-Q，导出公式驱动的三表与 DCF 工作簿，不调用付费终端，也不改账户。因子研究室的「矩阵透视」和港股前瞻页用 Perspective 查看研究表。`quantit dtale`、`quantit memray` 与 `quantit greeks` 只做本地检查，不改账户或晋级参数。可选 API 密钥只在本机配置，见 [.env.example](.env.example)。MIT。
