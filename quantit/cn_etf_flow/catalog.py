"""Ten core A-share broad-base ETFs and the T+1 classification thresholds.

The universe and numeric gates match XH-Mushi/national-team-etf-monitor
(config.CORE_ETFS and EOD_THRESHOLDS). Intraday, push and precursor settings
are intentionally absent.
"""

from __future__ import annotations

from types import SimpleNamespace

READ_ONLY_NOTE = (
    "只读观察 A 股宽基 ETF 的 T+1 收盘份额与净申赎。"
    "不触发模拟或实盘交易，不改 cn（durable_range_v2）或已退役 cn_etf，不写晋级参数。"
)
SOURCE_NOTE = (
    "分类阈值、60 日 Z-score 与跨管理人同步规则来自 XH-Mushi/national-team-etf-monitor，"
    "经作者同意移植。不含盘中分钟抓取、推送和稀有事件打分。"
)
EMPTY_REASON = "尚未同步 T+1 收盘份额。空库不会补造资金流。"
ATTRIBUTION = "XH-Mushi/national-team-etf-monitor"

BEHAVIOR_DEFENSE = "defense"
BEHAVIOR_ACCUMULATION = "accumulation"
BEHAVIOR_REDUCTION = "reduction"
BEHAVIOR_ROTATION = "rotation"
BEHAVIOR_NORMAL = "normal"

BEHAVIOR_LABELS = {
    BEHAVIOR_DEFENSE: "防守托底型",
    BEHAVIOR_ACCUMULATION: "进攻性买入型",
    BEHAVIOR_REDUCTION: "高位减持调节型",
    BEHAVIOR_ROTATION: "常态化调仓/结构轮动型",
    BEHAVIOR_NORMAL: "常规平静日",
}

# code, exchange, name, manager, index group. Order is the workbench display order.
CORE_ETFS = (
    {"code": "510300", "exchange": "SSE", "name": "沪深300ETF华泰柏瑞", "manager": "华泰柏瑞", "index_group": "沪深300"},
    {"code": "510330", "exchange": "SSE", "name": "沪深300ETF华夏", "manager": "华夏", "index_group": "沪深300"},
    {"code": "510310", "exchange": "SSE", "name": "沪深300ETF易方达", "manager": "易方达", "index_group": "沪深300"},
    {"code": "159919", "exchange": "SZSE", "name": "沪深300ETF嘉实", "manager": "嘉实", "index_group": "沪深300"},
    {"code": "510050", "exchange": "SSE", "name": "上证50ETF华夏", "manager": "华夏", "index_group": "上证50"},
    {"code": "510500", "exchange": "SSE", "name": "中证500ETF南方", "manager": "南方", "index_group": "中证500"},
    {"code": "512100", "exchange": "SSE", "name": "中证1000ETF南方", "manager": "南方", "index_group": "中证1000"},
    {"code": "159845", "exchange": "SZSE", "name": "中证1000ETF华夏", "manager": "华夏", "index_group": "中证1000"},
    {"code": "588000", "exchange": "SSE", "name": "科创50ETF华夏", "manager": "华夏", "index_group": "科创50"},
    {"code": "159915", "exchange": "SZSE", "name": "创业板ETF易方达", "manager": "易方达", "index_group": "创业板指"},
)

ETF_MAP = {item["code"]: item for item in CORE_ETFS}
SSE_CODES = tuple(item["code"] for item in CORE_ETFS if item["exchange"] == "SSE")
SZSE_CODES = tuple(item["code"] for item in CORE_ETFS if item["exchange"] == "SZSE")
MANAGERS = tuple(dict.fromkeys(item["manager"] for item in CORE_ETFS))
INDEX_GROUPS = tuple(dict.fromkeys(item["index_group"] for item in CORE_ETFS))

# Names follow the upstream EOD_THRESHOLDS block so a later audit can diff them.
THRESHOLDS = SimpleNamespace(
    zscore_window=60,
    zscore_min_periods=20,
    buy_min_flow_yi=30.0,
    buy_min_zscore=2.0,
    buy_super_flow_yi=80.0,
    buy_super_zscore=1.5,
    sell_max_flow_yi=-30.0,
    sell_max_zscore=-2.0,
    sell_super_flow_yi=-80.0,
    sell_super_zscore=-1.5,
    single_etf_sync_yi=2.0,
    min_sync_managers=3,
    min_sync_etfs=4,
    rotation_min_abs_yi=15.0,
    rotation_divergence_yi=8.0,
    cooldown_days=5,
    share_gap_days=10,
)
