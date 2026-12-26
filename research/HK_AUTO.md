# 港股多空模拟账户

在[模拟交易 → 港股正股与轮证](http://127.0.0.1:8000/hk-auto)查看开盘成交、盘中模型分、持仓及最近平仓。独立于原调度按钮和真实账户。交易品种为正股，空头是假定可借的模拟头寸，未模拟轮证、保证金或实际可借量。

2026-12-17 盘中切换至 V2。原 V1 账本保存在 ~/.quantit/hk-auto/archive-V1-2026-12-17_1510.json，旧快照保留。V2 独立以 100 万港元空仓启动，最早 12-18 开盘成交，快照以 V2_ 开头。复用 [V2 引擎](hk-v2/lab.py)，[前瞻适配](hk-v2/paper.py) 读取独立冻结的 paper.json、paper_weights.csv 和 seed.csv。除息后使用连续收益序列模拟，展示原始成交价。members.csv 采用 2026-12 的 95 只成分股，缺少新月份时沿用最新名单。更新时按月追加并确认行情覆盖，不覆盖历史行。

登录后由 com.quantit.hk-auto 每 180 秒检查香港交易所日历。同一时段只发布一次，按香港时间 09:35、10:35、11:35、13:10、14:10、15:10、15:45 扫描，16:20 冻结收盘。半日市最后两次改为 11:45 和 12:20。机器休眠或断网会错过盘中时段，恢复后只补最新时段，缺失收盘尝试用腾讯日线补齐。日历不涵盖临时停市。若价格缺失、超时、未成交或当日开盘成交记录冲突，保留上次快照，显示异常并重试。报价可能延迟，腾讯除息参考价有舍入误差。盘中日量未走完，早盘过亿候选可能偏少。

每天使用上次收盘信号按当天开盘价重建成交。收盘止盈、止损、趋势、市场过滤、到期均在下一开盘执行。盘中计划不产生额外成交。未触发退出时不会强换仓。状态文件为 ~/.quantit/hk-auto/report.json，历史快照在同目录 history，日线以日期命名，错误日志 scheduler.log。接口 GET /api/v1/hk-auto 只读。页面每 30 秒刷新。

重装和验证（仓库根目录，需 Python 3.11、macOS 用户会话）：

```sh
.venv311/bin/python -m pip install -e '.[hk-auto]' pytest
.venv311/bin/python scripts/install_hk_auto.py
.venv311/bin/python -m pytest tests/test_hk_auto.py research/hk-scan-20261217/test_replay.py -q
(cd web && npm run build && node tests/hk-auto.mjs)
```

单独停止调度用 `launchctl bootout gui/$(id -u)/com.quantit.hk-auto`，重新执行安装脚本恢复。只卸载本次登录会话，保留账本。

正股 V2 旁新增[轮证 AA 模拟](hk-wheel/README.md)，复用调度，独立账本保存在 ~/.quantit/hk-wheel。
