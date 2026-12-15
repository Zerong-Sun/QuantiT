"""Versioned research candidates, not a claim that every name passes quality.

Membership is a present-day research choice (2026-10-24). Historical results
using this list must disclose survivor/selection bias; financial gates are PIT.
Sectors group correlated exposures, rather than marketing theme labels.
"""
from __future__ import annotations

POOL_VERSION = "cn-quality-value-v1-2026-10-24"
# symbol, name, risk sector, accounting model, reason to investigate
_ROWS = (
    ("000333.SZ", "美的集团", "appliances", "industrial", "家电制造、渠道与研发"),
    ("000651.SZ", "格力电器", "appliances", "industrial", "空调制造与渠道"),
    ("600690.SS", "海尔智家", "appliances", "industrial", "全球家电品牌与服务网络"),
    ("600660.SS", "福耀玻璃", "auto_parts", "industrial", "汽车玻璃工艺与客户认证"),
    ("000338.SZ", "潍柴动力", "auto_parts", "industrial", "动力总成与服务网络"),
    ("600741.SS", "华域汽车", "auto_parts", "industrial", "汽车零部件配套体系"),
    ("002032.SZ", "苏泊尔", "appliances", "industrial", "炊具与小家电品牌"),
    ("002372.SZ", "伟星新材", "building_products", "industrial", "管材品牌与渠道；检查地产暴露"),
    ("600519.SS", "贵州茅台", "alcohol", "consumer", "品牌与渠道；检查需求变化"),
    ("000858.SZ", "五粮液", "alcohol", "consumer", "品牌与渠道；检查库存周期"),
    ("600600.SS", "青岛啤酒", "alcohol", "consumer", "啤酒品牌与渠道"),
    ("600887.SS", "伊利股份", "food", "consumer", "乳业品牌、冷链与渠道"),
    ("000895.SZ", "双汇发展", "food", "consumer", "肉制品生产与渠道"),
    ("603288.SS", "海天味业", "food", "consumer", "调味品品牌与渠道"),
    ("600900.SS", "长江电力", "utilities", "utility", "水电经营资产；检查来水与负债"),
    ("600025.SS", "华能水电", "utilities", "utility", "水电经营资产；检查来水与负债"),
    ("600886.SS", "国投电力", "utilities", "utility", "电力经营资产；检查资本开支"),
    ("600036.SS", "招商银行", "banks", "bank", "银行经营网络；单独检查资产质量"),
    ("601398.SS", "工商银行", "banks", "bank", "存款与经营网络；单独检查资产质量"),
    ("600276.SS", "恒瑞医药", "pharma", "industrial", "研发体系；检查研发与政策风险"),
    ("000538.SZ", "云南白药", "pharma", "consumer", "医药品牌；检查非主业收益"),
    ("600085.SS", "同仁堂", "pharma", "consumer", "医药品牌与渠道"),
    ("600406.SS", "国电南瑞", "grid_equipment", "industrial", "电网自动化；检查订单与回款"),
    ("601006.SS", "大秦铁路", "transport", "utility", "铁路运输资产；检查运量与资本开支"),
)
CANDIDATES = {s: {"name": n, "sector": sec, "model": model, "rationale": why,
    "disclosure_url": f"https://www.cninfo.com.cn/new/fulltextSearch?keyWord={s[:6]}",
    "status": "candidate_requires_financial_gate"} for s, n, sec, model, why in _ROWS}

