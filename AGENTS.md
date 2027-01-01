# QuantiT 维护入口

从仓库根目录工作。先读 [README](README.md)、[策略索引](docs/STRATEGIES.md) 和 [验收总表](docs/ACCEPTANCE.md)。本文件给出接手流程，子目录有专门说明时同时检查。请用中文汇报结果。

## 开工前

1. 执行 `git status -sb`、`git worktree list`、`git log -3 --oneline`。保留其他人的未提交工作，分清工作分支与主线。
2. 若任务依赖本地成果，执行 `.venv311/bin/python -m scripts.project_status`。逐库查看 `latest`、`snapshots` 与 `errors`。新机器缺少个人数据库很正常。先按[运行手册](docs/DATA.md)判断缺的是输入、训练产物还是发布快照。
3. 先确认目标 ID、市场、币种、数据截止日和交易时点。研究、重建回放、前瞻模拟各有独立状态。旧报告描述其署名日，运行状态以代码和对应账本为准。

## 从需求找到代码

| 要改的内容 | 入口与影响范围 |
|---|---|
| 交易台策略、启停、仓位 | [books.py](quantit/paper/books.py) → [catalog.py](quantit/strategy/catalog.py) → [runner.py](quantit/paper/runner.py)。同步检查 [参数](quantit/research/params.py)、[研究工厂](quantit/research/specs.py) 和工作台 |
| 每日回放 | [行情与公司行动](quantit/paper/history_data.py) → [逐日执行](quantit/paper/history.py) → [协议](quantit/paper/history_protocol.py) → [接口](quantit/api/history.py) |
| 美股与 VX 训练、风险研究 | [strategy_lab](quantit/research/strategy_lab/) 内按代查 equity、vx、round3、exposure、system 模块。版本库经 [只读 API](quantit/api/strategy_lab.py) 提供图表和下载 |
| 前瞻模型账户 | [paper.py](quantit/research/strategy_lab/paper.py) 的 WATCH 与事件账 → [forward.py](quantit/research/strategy_lab/forward.py) 的登记、估值与发布 |
| 港美多空、轮证 | [HK 调度](scripts/hk_auto.py)、[US 调度](scripts/us_auto.py) 导入 [research 下的独立模型](research/README.md)。hk-scan-20261217 仍提供 V2 所需输入 |
| 因子研究和影子目标 | [因子构建](quantit/research/factor_lab.py)、[发布目录](scripts/build_research_catalog.py)、[月度登记](scripts/update_focus.py)、[API](quantit/api/factor_lab.py)、研究室对比视图 |
| 自动运行与提醒 | [运行目录](quantit/ops/runtime.py) → [只读 API](quantit/api/runtime_status.py) → 组合监控「自动与提醒」。提醒时刻写在仓库内，不写账户 |
| 新闻与政策 | [本地库](quantit/news_policy/store.py) → [公开源刷新](quantit/news_policy/service.py) → [API](quantit/api/news_policy.py) → 交易台「新闻与政策」和运行对照页背景栏。失败保留旧条目，不补造新闻，不进入策略参数 |
| 特殊情形 | [本地库](quantit/special_situations/store.py) → [SEC 扫描](quantit/special_situations/scanner.py) → [API](quantit/api/special_situations.py) → 工作台「特殊情形」。只读事件研究，不触发交易，不改晋级参数。无合格机会时记录空扫描，禁止硬凑 |
| 基本面估值 | [本地库](quantit/fundamentals/store.py) → [SEC 读取](quantit/fundamentals/edgar.py) → [公式工作簿](quantit/fundamentals/workbook.py) → [API](quantit/api/fundamentals.py) → 工作台「基本面估值」。只读研究，不触发交易。缺 `SEC_EDGAR_USER_AGENT` 时不请求 EDGAR，不补造报表或一致预期 |
| 页面与路由 | [前端导航](web/src/App.tsx)、[API 路由](quantit/api/app.py)、[静态回退](quantit/api/frontend.py)、[组件](web/src/components/) 和 [UI 验收](web/tests/) |

## 修改边界

- 调试或验收优先使用临时目录、内存账户、数据库副本。安装服务、切换账户、执行 tick、晋级参数和回补订单都有写入副作用。纯研究任务不要触碰正在运行的账户。
- 运行中 SQLite 通过只读连接查询，备份用 SQLite backup。保留原始行情、已成交事件、协议和历史版本。旧协议校验失败先定位差异，再决定是否新建独立实验。不要为了通过校验重写摘要。
- 用决策当时可得的数据。记录标签到期、信号、执行、换月、手续费、基准和回撤频率。研究门槛先登记，看到结果后增加的检验标明探索性。修改训练时查 [研究目录](research/README.md) 中对应计划的哈希约束。
- 退役须同时核对策略工厂、后台调度、显式执行、候选缓存、历史续跑及界面。账户仍有持仓时单独报告。历史失败样本和审计流水保留。
- Git 只提交代码、必要输入、脱敏证据和文档。排除密钥、用户路径、账户库、持仓导出、临时下载和构建目录。公开推送前审阅 `git diff --cached --stat`、`git diff --cached --check` 及新增文件。

## 完工前

按[验收命令](docs/ACCEPTANCE.md)运行相关单测和跨模块检查。涉及 UI 时重新构建并在有快照的工作台跑浏览器套件。新增路由、账户或数据库时更新 README、策略表、`scripts/project_status.py` 和对应测试。交接写出实际结果、跳过项、未通过的模型条件、数据缺口和是否改变账户。
