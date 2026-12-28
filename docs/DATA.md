# 数据库与运行手册

[项目首页](../README.md) · [策略 ID](STRATEGIES.md) · [验收](ACCEPTANCE.md)

## 先确认数据在哪

默认根目录为 `~/.quantit/`。下表路径相对该目录。GitHub 保存代码和选择性研究证据，完整数据库留在本机。另一台机器可搭建空白工作台。若要逐笔复现当前账户，需要同一批输入、模型、参数、原始证据和对应账本的可信备份。

```sh
.venv311/bin/python -m scripts.project_status
.venv311/bin/python -m scripts.project_status --save
.venv311/bin/python -m scripts.project_status --root /path/to/copied-data
```

第一条只读，第二条另写 `audit/project-status.json`，第三条检查一份复制好的数据目录。缺库不会自动建空表。退出码 1 表示清单中的文件或一致性检查有异常。查看 `errors` 定位模块，另看 `snapshots.observatory.source_errors` 和 `snapshots.history.service` 判断外部源和服务状态。`stores` 中的 rows 和 latest 是代表表的行数与最大日期，无法保证所有证券同日齐备。小时线时间为 UTC。

| 数据域 | 存放位置 | 写入者与核对点 |
|---|---|---|
| 交易台 | `paper.db`，`research/active_params.yaml` | 主 API 的 PaperBroker、调度器及独立 cl 模块。7 个现金账户共享文件。以订单、成交和账户为准。评估标记不等于成交 |
| 日线、趋势、小时 | `market/daily.sqlite3`、`market/hourly.sqlite3`、`cache/watchlist_signals/signals.sqlite3` | 日线按来源隔离，异常行留在 daily_quarantine。趋势账户在 trend_books。小时柱按交易所时段收齐。展示库不能替代公司行动或成交行情 |
| 逐日回放 | `history/2026-07-01/` 下的 `books/*.db`、`feeds/`、`signals/`、`protocol*.json`、`report.json` | 五本续跑，六本只读。先导入原始 OHLCV、股息和拆股，再逐日记账和导出。旧协议及历史路径需要保留 |
| 港美多空、轮证 | `us-auto/`、`hk-auto/`、`hk-wheel/` | 登录任务按时段写 JSON。查看 report、status 及各时间点快照。轮证账嵌入港股报告，原始快照独立 |
| 港股正股与轮证矩阵 | `research/hk_matrix/20261226.sqlite3`、`rates/`、`hkex/` | [HK-Matrix-1](../research/hk-matrix/README.md) 离线发布。行情与财报另依赖 validation/hk_expanded、indices_cache、宏观库和 hk-wheel。按年备份港交所月包。只读检查锁定组、模型标签到期及矩阵完整性 |
| 认购退出检验 | `research/hk_matrix/20261226-call-flex10.sqlite3` | [补充研究](../research/hk-wheel/CALL_FLEX10.md) 保存 12 组 AA 组合、36 组港交所退出对照，按冻结证据逐项核对。生成矩阵报告时同目录自动读取。独立于前瞻库 |
| 港股前瞻观察 | `research/hk_matrix/forward/observations.sqlite3`、同目录 `inputs/` 和 `collector.log` | [HK-Matrix-F1](../research/hk-matrix/FORWARD.md) 保存登记、每日排名、信号、漏采、结算及采集状态。备份时包含独立行情缓存和港交所原包。界面只读 |
| 因子与影子账户 | `research/factor_lab/` 下的 `results/`、`shadow_decisions.sqlite3`、`validation/focus.sqlite3` | 因子目录、月度目标和结算分开维护。数据库与导出必须用同一模型和月份 |
| 宏观及事件 | `observatory/series/`、`observatory/raw/`、`observatory/news.json` | API 后台约 6 小时查宏观，15 分钟查新闻。FRED CSV 返回 403 时校验同源公开表，失败保留旧值。首次发布日期和修订后的所属期需要区分 |
| 新闻与政策 | `news/news_policy.sqlite3` | 交易台「新闻与政策」读取本地库。公开 RSS / 金管局接口写入 feed 条目，也可手工补记。路径可用 `QUANTIT_NEWS_POLICY_DB` 重定向。来源失败保留旧条目，不补造新闻。`QUANTIT_NEWS_POLICY=0` 关闭后台刷新 |
| 特殊情形 | `special_situations/special_situations.sqlite3` | 工作台「特殊情形」只读本地扫描库。SEC 原文写入机会与六问审计。路径可用 `QUANTIT_SPECIAL_SITUATIONS_DB` 重定向。联网扫描需要 `SEC_EDGAR_USER_AGENT`。未安装 `edgartools` 或离线时降级，不补造机会 |
| 宽基 ETF 资金 | `cn_etf_flow/cn_etf_flow.sqlite3` | 工作台「宽基ETF资金」只读 T+1 收盘份额。规则来自 [XH-Mushi/national-team-etf-monitor](https://github.com/XH-Mushi/national-team-etf-monitor)，经作者同意移植。路径可用 `QUANTIT_CN_ETF_FLOW_DB` 重定向。可选依赖 `.[cn-etf-flow]` 提供 akshare。未安装或断网时保留旧分类，不补造资金流。不读写 `cn` 或已退役 `cn_etf` |
| 本地原始研究 | `strategy-lab/` 下的 `equity.sqlite3`、`futures.sqlite3`、`macro.sqlite3`、`vx-early.sqlite3` | 个股面板、真实 VX 合约、滞后宏观、早期压力样本。原档和下载摘要随版本保存 |
| 研究发布 | `strategy-lab/` 下的 `*-study.sqlite3`、`equity-v2.sqlite3`、`*-v2.json`、`round3/` 至 `round5/` | 三代另有股票和期货训练库。三至五代有 5 份 review.sqlite3，含四代 proxy 和 recovery。API 校验 artifacts 摘要后只读返回 |
| 研究前瞻 | `strategy-lab/strategy-paper.sqlite3`、`strategy-paper.json`、`forward/` | events 保存开户、信号、成交与估值，studies 固定研究版本。检查 JSON 中版本、持仓、待执行和现金是否与最新事件相同 |
| A 股、闭环及外围缓存 | `cn_durable/`、`cn_quality/`、`closeloop/`、`indices_cache/`、`cache/` | 财报、公告、估值与行业证据，Qlib 面板、因子实验及指数缓存。缺失时按模块显示不可用、暂停新增或进入样例模式 |

35 个核心 SQLite 文件包括 1 个交易台库、3 个行情观察库、2 个因子库、11 个历史库、3 个港股矩阵、退出实验与观察库和 15 个策略研究及前瞻库。新闻政策库按可选快照单列。备份、归档副本、模型副本与复现实验不重复计数。JSON、Parquet、CSV 和原始下载另计。检查器只对指定发布物做内容校验，不承诺校验全部外部文件。

## 恢复和同步顺序

1. 先按[首页](../README.md)安装并启动。已有服务时先查看 `curl -fsS http://127.0.0.1:8000/api/health`。本机工作台使用 8000，前端开发使用 5173。常驻服务说明见[运行维护](../knowledge_base/11_paper/runners.md)。
2. 用 `.venv311/bin/python -m scripts.sync_daily` 更新观察池和交易台股票日线。逐项查 pending 和 `/coverage`。小时线按需或收盘扫描。观测站缓存位置可由 `QUANTIT_OBSERVATORY_ROOT` 指定。检查器按默认目录结构读取，重定向后另查实际路径。
3. 恢复研究缓存时先查[因子实验](../research/FACTOR_LAB.md)、[成分覆盖](../research/US_MEMBERSHIP_AUDIT.md)和[美股建库](../research/EQUITY_DATA.md)。有对应缓存后，执行下方前两条命令重建发布目录并从月度目标库刷新重点跟踪。刷新不会生成新的月度决策。新月份需另按[冻结流程](../research/FOCUS_20261216.md)登记和结算。
4. 需要重新训练时在隔离目录按[一代协议](../research/STRATEGY_LAB.md)、[二代协议](../research/STRATEGY_PAPER.md)和[后续轮次](../research/README.md)逐级构建。训练输出有版本关联，不能用最新行情覆盖旧实验后沿用原结论。注册计划和发布是两个步骤。
5. 第三条命令会**推进前瞻模拟账**，可能登记信号和模拟成交。仅在明确需要更新并核对模型版本后运行。第四条命令可随时只读核验历史。

```sh
.venv311/bin/python -m scripts.build_research_catalog
.venv311/bin/python -c 'from scripts.update_focus import refresh; refresh()'
.venv311/bin/python -m scripts.strategy_paper
.venv311/bin/python -m scripts.check_history_ledger
```

### 港股轮证收盘恢复

收盘后，`scripts.project_status` 核对 V2 发布时点、内嵌的轮证导出、`hk-wheel/YYYY-MM-DD_HHMM.json` 和 `hk-wheel/YYYY-MM-DD.json`。调度再次读取时，若只剩一份完整收盘记录，会据此恢复另一份。若两份内容冲突或记录不全，保留原件并报错，核对备份后再处理。整日漏采时只重建以前的计划和持仓，不补开新计划。盘中没有收盘账，独立一日对照另存于 `one_day/`。

### 港股前瞻观察

只读接口为 `GET /api/v1/hk-matrix/forward` 和 `GET /api/v1/hk-matrix/report`。后者需要 `research/hk_matrix/20261226.html`。网页不触发采集。用 `scripts.project_status` 分别核对登记、最近检查时间、漏采和待结算数量。超过一小时无检查时页面提示异常。

已登记的库需要 API 与采集环境都能读取 XHKG 日历。安装器先用 `--register-only` 核对或创建登记，再由登录任务执行采集。只读验收按香港时间验证排名、样本、入场、到期和漏采。各组的 `zeroRecovery` 包含在已结算数内，`benchmarkCount` 小于已结算数时隐藏对照均值。行情暂缺时重试原日期和原合约。港交所月包按最早能覆盖所需交易日的有效归档取数，缺整日时可取后续完整版本，保留旧包。摘要不符须先核对原件。

登记前需具备冻结的港股矩阵发布库、成分公告、财报和估值输入。使用首页的 Python 3.11 环境，季度公告解析另依赖 PyMuPDF（本机 1.24.14）。在 macOS 运行 `.venv311/bin/python -m scripts.install_hk_forward` 会**创建登记并安装当前用户的定时任务**。已有账本不重置，配置不同的同名任务不覆盖。手动执行 `.venv311/bin/python -m scripts.hk_forward` 仅按当前时间检查并推进。停用本次登录的调度可用 `launchctl bootout "gui/$(id -u)/com.quantit.hk-forward"`，保留账本。

按 XHKG 日历在港股收盘至少 30 分钟且香港时间 15:30 后采集，正常全日市从 16:30 开始。下一交易日 09:00 前应保持登录、机器唤醒且可联网。新浪行情、滞后宏观及港交所月包按日期缓存，月包可能次日凌晨才发布。窗口内缺数重试，逾时记录漏采，已有登记仍可等待结算。0823.HK 缺复权文件，按新浪与腾讯双源核对的原价处理，未计分派。

按上月末成分，名单已核验至 2027 年 3 月。4 月起在 `forward/inputs/hsi_reviews.json` 按季度顺序追加官方恒指公告记录，JSON 数组每项含公告文件名时间戳 `stamp`（YYYYMMDDTHHMMSS）和 PDF 的 `sha256`。程序验证名单连续性，缺记录暂停。估值按月更新并滞后 31 日，已披露年报沿用研究输入，报告期超过 730 日剔除。新年报需另核公告并更新输入，勿改旧信号和冻结发布库。

### 历史回放限流时

`scripts/run_history_service.py` 由历史任务运行。已登记窗口不重复下载。仅当常规下载失败、三地已收盘且需要人工补数时，再准备全新目录。以下例子只准备输入，不动账户。脚本从 Yahoo Chart 取原始行情和公司行动，复用原有质量门禁及腾讯独立核价。港股最后一日若缺收盘价，只有同日 Yahoo 最新价与腾讯全套 OHLCV 一致才可使用。日期、币种、拆股和退市仍需逐项核对。

```sh
H="$HOME/.quantit/history/2026-07-01"
.venv311/bin/python -m scripts.history_snapshot "$H/feeds/verified-YYYYMMDD-v1" --end YYYY-MM-DD
```

把示例日期替换为共同已完成交易日。指定新目录，检查 manifest、原档哈希、公司行动、缺失与前次终值。先用备份副本按[历史操作](../research/JULY_HISTORY_OPERATIONS.md)回放，传入实际 feed 与已验证 signals 路径，再核对现金、费用、权益、旧逐日记录及归档库不变。确认无其他写入任务后按同一协议推进原目录。服务记录的 completed_key 必须对应三地实际成功续跑的截止日，失败时保留重试状态。本机旧服务仍引用 `.venv/bin/python` 执行回放，`.venv311` 负责采集与研究。新部署没有旧解释器时回放沿用启动服务的解释器。

### 账户中断与恢复

交易台与逐日回放独立。缺失期间需要重建交易台时，使用 `python -m quantit.paper.recovery --help`，将 `--source` 指向现有账本，`--output` 和 `--data-dir` 指向新的隔离目录。核对 manifest、protocol、result 和 recovery_days，先确认衍生品历史报价及阻断原因。详见[恢复报告](../research/RECOVERY_2026-10-20.md)。不要把逐日回放成交回填到交易台。

运行中的 SQLite 用 `sqlite3.Connection.backup` 备份。停写后再考虑替换目标文件，恢复前保留原文件、参数和服务配置。模拟清仓原始凭证存于 `retired/20261220/`。临时文件、账户和 API 密钥均留在本机。

## macOS 服务与外部数据

| launchd 标签 | 入口 | 行为 |
|---|---|---|
| `com.quantit.paper` | [主服务](../scripts/run_service.py) | 守护 API 和主调度。`QUANTIT_RUNNER=0` 仅停主调度，`QUANTIT_CLOSELOOP=0`、`QUANTIT_OBSERVATORY=0`、`QUANTIT_WATCHLIST=0` 分别关闭对应后台进程内任务 |
| `com.quantit.history` | [逐日服务](../scripts/run_history_service.py) | 按各市场收盘窗口续跑，失败保留上次数据 |
| `com.quantit.us-auto` · `com.quantit.hk-auto` | [美股](../scripts/us_auto.py) · [港股](../scripts/hk_auto.py) | 每 180 秒检查时段，港股另发布轮证账 |
| `com.quantit.strategy-paper` | [策略模拟](../scripts/strategy_paper.py) | 每 30 分钟检查开户版本和可执行窗口 |
| `com.quantit.hk-forward` | [港股前瞻采集](../scripts/hk_forward.py) | 登录时启动，每 15 分钟检查。仅写独立研究目录，不调用交易台 |

`launchctl print "gui/$(id -u)/com.quantit.history"` 可查单个任务。标签相互独立，关闭浏览器不会停止服务。安装脚本会更改调度，请先确认没有手工运行的同类任务。

定时提醒与上述自动任务分开。提醒只读报告，不写账户。时刻按 Asia/Shanghai 登记在 `quantit/ops/runtime.py`，工作台 `/runtime` 读取该清单；当前环境读不到 launchd 或仓库外的 Codex 文件时，仍显示登记时刻，本机是否加载标为未知。

| 提醒 | 时刻 |
|---|---|
| 月度重点跟踪 | 周一、周四 09:30 |
| 港股开盘 | 交易日 09:35 |
| 港股半日市收盘前 | 半日市 11:45 |
| 港股午间 | 交易日 12:05 |
| 港股全日市收盘前 | 全日市 15:45 |
| 美股开盘后约 30 分钟 | 工作日 22:00 与 23:00 |
| 美股收盘前 | 周二至周六 00:45、01:45、03:45、04:45 |
| 特殊与重大事件汇报 | 每日 12:00，含周末与节假日（cron `0 12 * * *`） |

CLI 的 `quantit news --symbol AAPL` 依赖 Finnhub 密钥。`quantit news-policy refresh` 从公开订阅源更新 `news/news_policy.sqlite3`，`quantit news-policy list` 只读本地库。`quantit special-situations scan` 扫描近期 SEC 文件并写入独立库，`list` 与 `daily-digest` 只读本地记录。`quantit cn-etf-flow sync` 把 A 股宽基 ETF 的 T+1 收盘份额写入 `cn_etf_flow/cn_etf_flow.sqlite3`，`status` 与 `events` 只读该库。未安装 akshare 或行情源失败时不补造资金流。`quantit brief` 写入 `research/briefs/`，可选 `--llm` 仅生成 `research/policy_proposals/` 提案。需要的本机变量见 [.env.example](../.env.example)，新闻不会自动修改 [主题日历](../quantit/policy/data/hstech_regimes.yaml)。
