"""Live strategy catalog for the paper terminal.

Parameter values are read from strategy ``__init__`` defaults and from the
HK universe / score-weight constants, so the UI stays in sync when those
change. Narrative copy lives here — update it in the same change as the
strategy logic.
"""

from __future__ import annotations

import inspect
from typing import Any, Callable

from quantit.features.regime import DEMAND_WEIGHT, INTL_WEIGHT, POLICY_WEIGHT
from quantit.markets.cn import CN_ETF_NAMES, CN_ETF_THEMES, CN_STOCK_UNIVERSE
from quantit.markets.hk import HK_NAMES, HSTECH_THEMES
from quantit.research.universes import CN_QUALITY, HK_QUALITY
from quantit.strategy.cn_book import CNQualityBookStrategy
from quantit.strategy.hk_book import HKQualityBookStrategy
from quantit.strategy.regime import ThemeRotationStrategy
from quantit.strategy.technical import MACrossoverStrategy, RSIMeanReversionStrategy
from quantit.strategy.tsmom import TSMOMStrategy

PARAM_HELP: dict[str, str] = {
    "entry_discount": "首档买入所需估值折价；每增加一档要求更高安全边际。",
    "tranche_gap": "相邻加仓档的折价差距。",
    "max_name_weight": "单只股票占账户权益上限。",
    "max_sector_weight": "同一风险行业占账户权益上限。",
    "max_gross": "股票总仓位上限；其余为现金，不加杠杆。",
    "rebalance_days": "新增仓位评估间隔（交易日），风险退出逐日检查。",
    "entry_mode": "direct=直接逆向；stabilized=估值合格且价格企稳。",
    "min_upside": "相对动态估值中枢所需最低修复空间。",
    "min_vol": "126日年化波动率下限。",
    "max_vol": "126日年化波动率上限。",
    "min_spread": "历史估值80/20分位比值减一的最低要求。",
    "stop_loss": "相对本轮入场信号基准的最大价格损失。",
    "trailing_stop": "曾获利8%后的最大高点回撤。",
    "max_hold_days": "本轮最长持有自然日数；到期退出复核。",
    "cooldown_days": "退出后的最短等待自然日数。",
    "fast_period": "Fast SMA lookback (bars).",
    "slow_period": "Slow SMA lookback (bars).",
    "position_pct": "Fraction of cash to deploy on a buy.",
    "period": "RSI lookback (bars).",
    "buy_threshold": "Buy when RSI is below this.",
    "sell_threshold": "Sell when RSI is above this.",
    "cash_threshold": "If the best theme score is below this, raise cash.",
    "risk_off_invested": "Target invested weight in risk-off (rest is cash).",
    "equal_weight_band": "If theme-score range is tighter than this, equal-weight.",
    "turnover_band": "Skip a name if the qty change vs current is within this band.",
    "lookback": "Return lookback in bars (252 ≈ 12 months).",
    "skip": "Skip the most recent bars to avoid 1-month reversal.",
    "target_vol": "Annualized volatility target; quality books shrink the sleeve only (no leverage).",
    "vol_lookback": "Bars used to estimate realized volatility.",
    "vol_floor": "Minimum realized vol so size cannot explode.",
    "max_position_pct": "Cap on equity deployed in the name.",
    "rebalance_band": "Ignore size changes smaller than this fraction of the current position.",
    "cash_buffer": "Reserve this fraction of estimated post-sell cash when scaling buys (1.0 = use all).",
    "risk_off_scale": "When momentum is off, hold this fraction of the risk-on sleeve.",
    "invested_on": "Typical equity fraction when basket momentum is positive (~90%).",
    "invested_strong": "Book cap when skipped-lookback momentum is at least strong_mom (~95%).",
    "strong_mom": "Momentum hurdle (e.g. 0.20 = +20%) to use invested_strong instead of invested_on.",
    "max_leverage": "Upper bound on target_vol / realized_vol. The book is capped at invested_strong (~95%), so values above invested_strong/invested_on (~1.06) have no effect.",
    "weighting": "Inside the sleeve: dual_mom (absolute+relative), inv_vol (vol-parity), or equal (1/n).",
}


def _init_defaults(cls: type, skip: frozenset[str] = frozenset()) -> dict[str, Any]:
    sig = inspect.signature(cls.__init__)
    out: dict[str, Any] = {}
    for name, param in sig.parameters.items():
        if name == "self" or name in skip:
            continue
        if param.default is inspect.Parameter.empty:
            continue
        out[name] = param.default
    return out


def _params(cls: type, skip: frozenset[str] = frozenset()) -> list[dict[str, Any]]:
    rows = []
    for name, value in _init_defaults(cls, skip=skip).items():
        rows.append(
            {
                "name": name,
                "value": value,
                "type": type(value).__name__,
                "description": PARAM_HELP.get(name, ""),
            }
        )
    return rows


def _theme_universe() -> dict[str, list[dict[str, str]]]:
    out: dict[str, list[dict[str, str]]] = {}
    for theme, members in HSTECH_THEMES.items():
        out[theme] = [{"symbol": s, "name": HK_NAMES.get(s, s)} for s in members]
    return out


def _cn_etf_universe() -> dict[str, list[dict[str, str]]]:
    out: dict[str, list[dict[str, str]]] = {}
    for theme, members in CN_ETF_THEMES.items():
        out[theme] = [{"symbol": s, "name": CN_ETF_NAMES.get(s, s)} for s in members]
    return out


def _ma_entry() -> dict[str, Any]:
    return {
        "id": "ma_crossover",
        "name": "MA Crossover",
        "class_name": MACrossoverStrategy.__name__,
        "markets": ["us"],
        "book_id": "us_book",
        "horizon": "Daily, single-name",
        "summary": inspect.getdoc(MACrossoverStrategy) or "",
        "thesis": (
            "Trend following. A fast SMA crossing above a slow SMA is treated as "
            "momentum turning up; a cross below as momentum turning down. Used on "
            "US single names at daily bars."
        ),
        "rules": [
            "If SMA(fast) is above SMA(slow) and the book is flat, buy with position_pct of cash (cross or already-in-trend).",
            "If SMA(fast) crosses below SMA(slow) and a long is held, sell all.",
            "When the trend is down, this card yields to RSI mean reversion so the two rules do not share a slot.",
            "Paper fills at the delayed last print. Backtests still fill on the next bar's open unless configured otherwise.",
            "Paper runner also buys a 21–90 DTE ATM call overlay (~5% of US seed) on a buy, and closes those calls on a sell.",
            "Live on the us_book account; the US quality TSMOM book does not share this cash or overlay.",
        ],
        "parameters": _params(MACrossoverStrategy),
        "universe": None,
        "score_weights": None,
    }


def _rsi_entry() -> dict[str, Any]:
    return {
        "id": "rsi_mean_reversion",
        "name": "RSI Mean Reversion",
        "class_name": RSIMeanReversionStrategy.__name__,
        "markets": ["us"],
        "book_id": "us_book",
        "horizon": "Daily, single-name",
        "summary": inspect.getdoc(RSIMeanReversionStrategy) or "",
        "thesis": (
            "Mean reversion, armed only when the 10/30 SMA trend is down. RSI below "
            "the buy threshold is treated as short-term oversold; above the sell "
            "threshold as overbought. Ignored in an uptrend so it cannot fight MA."
        ),
        "rules": [
            "Only when SMA(fast) <= SMA(slow): if RSI < buy_threshold and the book is flat, buy.",
            "Only when SMA(fast) <= SMA(slow): if RSI > sell_threshold and a long is held, sell all.",
            "No shorting. Neutral RSI is a hold. Death-cross MA exits still win over an RSI buy.",
        ],
        "parameters": _params(RSIMeanReversionStrategy),
        "universe": None,
        "score_weights": None,
    }


def _theme_entry() -> dict[str, Any]:
    return {
        "id": "theme_rotation",
        "name": "HK Tech Theme Rotation",
        "class_name": ThemeRotationStrategy.__name__,
        "markets": ["hk"],
        "book_id": "hk_theme",
        "horizon": "Daily, multi-asset",
        "summary": inspect.getdoc(ThemeRotationStrategy) or "",
        "thesis": (
            "Long-horizon Hang Seng TECH / Chinese-internet allocation. Capital rotates "
            "across platforms, hardware, semis, and EV — not finance/property and not "
            "intraday. Composite score mixes supply-demand, the policy calendar, and "
            "international macros."
        ),
        "rules": [
            "Rebalance each session (paper: at most once per calendar day). Skip a name if the qty change vs current is within turnover_band.",
            "Score = demand + policy + international (weights below), each clipped to [-2, 2].",
            "If the best theme score is below cash_threshold, invest only risk_off_invested and hold the rest in cash.",
            "Otherwise softmax theme scores into weights; equal-weight when the score range is inside equal_weight_band.",
            "Spread each theme's weight equally across members that have a quote that day.",
            "If a name cannot fill one board lot at this book size, its weight goes to 3033.HK (Hang Seng TECH ETF) or stays cash.",
            "Separately, the paper runner applies the same daily trend/RSI book to a 5-digit warrant/CBBC watchlist (~5% of HK seed per name).",
            "Live on the hk_theme account; HK quality TSMOM does not share this cash or the warrant overlay.",
        ],
        "parameters": _params(ThemeRotationStrategy, skip=frozenset({"scores", "themes"})),
        "universe": _theme_universe(),
        "score_weights": {
            "demand": DEMAND_WEIGHT,
            "policy": POLICY_WEIGHT,
            "international": INTL_WEIGHT,
        },
    }


def _hk_quality_universe() -> dict[str, list[dict[str, str]]]:
    return {
        "quality": [{"symbol": s, "name": HK_NAMES.get(s, s)} for s in HK_QUALITY],
    }


def _cn_quality_universe() -> dict[str, list[dict[str, str]]]:
    return {
        "quality": [{"symbol": s, "name": CN_STOCK_UNIVERSE.get(s, s)} for s in CN_QUALITY],
    }


def _hk_quality_entry() -> dict[str, Any]:
    return {
        "id": "hk_quality_book",
        "name": "HK Quality Basket TSMOM",
        "class_name": HKQualityBookStrategy.__name__,
        "markets": ["hk"],
        "book_id": "hk",
        "horizon": "Daily, multi-asset",
        "summary": inspect.getdoc(HKQualityBookStrategy) or "",
        "thesis": (
            "One time-series momentum signal on an equal-weight book of operating "
            "Hong Kong blue chips (grid, bank, insurance, exchange, industrials). "
            "Not Hang Seng TECH rotation. Price only — quality labels pick the pool."
        ),
        "rules": [
            "Rebalance each session (paper: at most once per calendar day). Skip a name if the qty change vs current is within turnover_band.",
            "Momentum = skipped lookback return of the equal-weight close index.",
            "If momentum > 0, target invested_on (~90%). Vol scale may lever up, but only a strong signal (momentum ≥ strong_mom) may fill to invested_strong (~95%). Always leave cash.",
            "If momentum ≤ 0, hold risk_off_scale of equity (not forced to half-cash), then apply the same vol scale without the 95% cap.",
            "Split the sleeve by dual momentum (positive own-price names, relative + inv-vol). weighting=inv_vol or equal to disable. Names that cannot fill one board lot stay out; residual is cash, not 3033.HK.",
            "Paper runner books this card on the hk account (separate from Hang Seng TECH rotation).",
        ],
        "parameters": _params(HKQualityBookStrategy, skip=frozenset({"universe"})),
        "universe": _hk_quality_universe(),
        "score_weights": None,
    }


def _cn_quality_entry() -> dict[str, Any]:
    from quantit.research.params import strategy_params
    if strategy_params("cn_quality_book").get("strategy_mode")=="durable_range_v2":
        from quantit.strategy.cn_durable import DEFAULTS
        from quantit.data.cn_durable_pool import DURABLE_CANDIDATES, POOL_VERSION
        params={**DEFAULTS,**strategy_params("cn_quality_book")}
        universe={}
        for symbol,meta in DURABLE_CANDIDATES.items():
            universe.setdefault(meta["sector_name"],[]).append({"symbol":symbol,"name":meta["name"]})
        return {"id":"cn_quality_book","name":"A股质量 · 经营韧性波段","class_name":"CNDurableSwingStrategy",
            "markets":["cn"],"book_id":"cn","horizon":"日线决策，分批进出；不预设一年两轮",
            "summary":"经营韧性与披露风险筛选；低位分批建仓，按实际持仓成本止损。",
            "thesis":"企业持续经营提供筛选依据，历史价格区间提供买卖位置；不假设股价必然涨回原高点。",
            "rules":[
                "172家研究候选，逐日以当时可用财务、年报审计、公告标题和股权质押数据决定准入；缺证据禁止新增仓位。",
                "五个已知连续年度至少四年扣非盈利且最近两年盈利；经营现金流、回报、杠杆与最新盈利/收入另设门槛，银行单独检查。",
                "过去252日区间振幅≥25%，从高位回落≥15%，位置≤25%，站上5日均线且3日收益为正后首买。",
                "按单股预算40%/35%/25%分三笔；后两笔较首次实际成交价低8%/16%，两笔间隔至少5自然日，区间位置≤50%；只按实际成交推进阶段。",
                "浮盈12%/22%/32%分三档退出；或区间位置65%/85%/98%且对应浮盈≥6%/10%/14%。开始卖出后不再加仓。",
                "含买入手续费的持仓均价浮亏15%退出；曾浮盈15%后从价格峰值回落8%退出；最长持有365自然日，退出后冷却20自然日。跳空可使实际损失超过15%。",
                "A档单股12%，B档8%，行业25%，医药与医疗服务共用25%预算，总仓位90%，无杠杆。已识别风险或经营门槛失效退出；只有风险证据缺失时冻结新增仓位。",
                "今日候选回看有选择偏差；最近一年为探索性检验，缺完整历史财报版本，不能视作无偏收益承诺。"],
            "parameters":[{"name":k,"value":v,"type":type(v).__name__,"description":("相对含买入费用的实际持仓均价止损触发线；非成交损失保证" if k=="stop_loss" else "短期止跌：5日均线与3日收益确认，不强制估值折价" if k=="entry_mode" else PARAM_HELP.get(k,""))} for k,v in params.items()],
            "universe":universe,"score_weights":None,"pool_version":POOL_VERSION}
    from quantit.data.cn_quality_pool import POOL_VERSION
    return {
        "id": "cn_quality_book", "name": "A股质量 · 估值修复",
        "class_name": CNQualityBookStrategy.__name__, "markets": ["cn"], "book_id": "cn",
        "horizon": "周度买入评估，逐日风险退出", "summary": inspect.getdoc(CNQualityBookStrategy) or "",
        "thesis": "持续盈利与现金流筛选企业；在动态估值中枢之下分批买入，修复后分批退出。无固定年度交易次数，允许现金等待。",
        "rules": [
            "候选池不是自动入选池：连续五年扣非盈利、资本回报和现金流检查；银行单独检查不良率、拨备和核心资本。",
            "财务数据按较晚公告/更新时间加一天使用；缺失、过期或估值历史不足时禁止新买入。",
            "过去五年估值中位数与最新基本面构成动态中枢，并设置估值倍数上限；不使用去年股价高点作为天花板。",
            "折价20%/28%/36%对应三档；每次周度评估最多增加一档，默认等待20日均线与5日收益企稳。",
            "修复至折价8%/0%时减仓，溢价10%退出；经营恶化、22%损失、获利后12%回撤或365天复核退出。",
            "单股上限10%，相关行业25%，总仓位80%；不足一手留现金，不转投ETF。",
            "当前候选池回看存在选择偏差；历史业绩是研究证据，未声称已通过全市场无偏验证。",
        ],
        "parameters": _params(CNQualityBookStrategy, skip=frozenset({"universe", "panels"})),
        "universe": _cn_quality_universe(), "score_weights": None, "pool_version": POOL_VERSION,
    }


def _cn_etf_entry() -> dict[str, Any]:
    return {
        "id": "cn_etf_rotation",
        "name": "CN Industry ETF Rotation",
        "class_name": ThemeRotationStrategy.__name__,
        "markets": ["cn"],
        "book_id": "cn_etf",
        "horizon": "Daily, multi-asset",
        "summary": (
            "Allocate onshore A-share industry ETFs from precomputed regime scores. "
            "Rebalances each session; turnover_band skips tiny quantity changes."
        ),
        "thesis": (
            "Long-horizon onshore industry-ETF allocation. Capital rotates across "
            "semiconductors, new energy / NEV, healthcare, and defense — not single-name "
            "A-shares and not intraday. Composite score mixes ETF demand versus CSI 300, "
            "an industrial-policy calendar, and international macros."
        ),
        "rules": [
            "Rebalance each session (paper: at most once per calendar day). Skip a name if the qty change vs current is within turnover_band.",
            "Score = demand + policy + international (weights below), each clipped to [-2, 2].",
            "Demand is theme relative volume plus cumulative return versus 510300.SS.",
            "If the best theme score is below cash_threshold, invest only risk_off_invested and hold the rest in cash.",
            "Otherwise softmax theme scores into weights; equal-weight when the score range is inside equal_weight_band.",
            "Spread each theme's weight equally across members that have a quote that day.",
            "If a name cannot fill one 100-share lot at this book size, its weight goes to 510300.SS (CSI 300 ETF) or stays cash.",
            "Onshore ETFs are stamp-duty exempt; T+1 still applies.",
            "Live on the cn_etf account (research OOS failed; isolated so it cannot damage the CN quality book).",
        ],
        "parameters": _params(ThemeRotationStrategy, skip=frozenset({"scores", "themes"})),
        "universe": _cn_etf_universe(),
        "score_weights": {
            "demand": DEMAND_WEIGHT,
            "policy": POLICY_WEIGHT,
            "international": INTL_WEIGHT,
        },
    }


def _tsmom_entry() -> dict[str, Any]:
    return {
        "id": "tsmom",
        "name": "Time-Series Momentum",
        "class_name": TSMOMStrategy.__name__,
        "markets": ["us"],
        "book_id": "us",
        "horizon": "Daily, single-name",
        "summary": inspect.getdoc(TSMOMStrategy) or "",
        "thesis": (
            "Own-price trend. The sign of the skipped 12-month return decides whether "
            "to hold the name; position size targets a constant annualized volatility. "
            "When momentum is non-positive, scale down to risk_off_scale of the "
            "vol-target size (default 0.3; 0 means cash). No shorting."
        ),
        "rules": [
            "Momentum = close[t-skip] / close[t-lookback] - 1 (default skip 21, lookback 252).",
            "If momentum > 0, size so notional vol ≈ target_vol, capped by max_position_pct.",
            "If momentum ≤ 0, scale to risk_off_scale of the vol-target size (default 0.3; 0 means cash).",
            "Resize when the target quantity moves by more than rebalance_band.",
            "Paper runner books this card on the us quality account (MA/RSI live on us_book).",
        ],
        "parameters": _params(TSMOMStrategy),
        "universe": None,
        "score_weights": None,
    }


def _closeloop_entry() -> dict[str, Any]:
    return {
        "id": "closeloop",
        "name": "Closeloop CSI300 Alpha101",
        "class_name": "LoopWorker",
        "markets": ["cl"],
        "book_id": "cl",
        "horizon": "Daily, CSI300 cross-section",
        "summary": (
            "Research loop over Alpha101 factors on a CSI300 dump. "
            "The first factor that passes IC/IR gates each day books a top-5 equal-weight sleeve on cl."
        ),
        "thesis": (
            "Isolated A-share research book. Factors are validated on the Qlib-shaped dump, "
            "never auto-promoted onto US/HK/CN paper cash."
        ),
        "rules": [
            "Requires ~/.quantit/closeloop/qlib_cn/panel.parquet (closeloop ingest). Fixture mode does not place orders.",
            "Each background step evaluates the next Alpha101 spec against IC mean, IC IR, and quantile-spread gates.",
            "The first passing factor of the calendar day becomes a long-only top-5 equal-weight TargetBook.",
            "Fills use dump last close plus cl venue slippage/commission. T+1. Lots of 100.",
            "Live on the cl account only.",
        ],
        "parameters": [],
        "universe": None,
        "score_weights": None,
    }


_BUILDERS: dict[str, Callable[[], dict[str, Any]]] = {
    "ma_crossover": _ma_entry,
    "rsi_mean_reversion": _rsi_entry,
    "tsmom": _tsmom_entry,
    "hk_quality_book": _hk_quality_entry,
    "cn_quality_book": _cn_quality_entry,
    "theme_rotation": _theme_entry,
    "cn_etf_rotation": _cn_etf_entry,
    "closeloop": _closeloop_entry,
}


def list_strategies(market: str | None = None) -> list[dict[str, Any]]:
    """Return catalog entries, optionally filtered by market or book id."""
    from quantit.paper.books import venue_of

    entries = [builder() for builder in _BUILDERS.values()]
    if market:
        venue = venue_of(market)
        entries = [
            e
            for e in entries
            if venue in e["markets"] or market in e["markets"] or e.get("book_id") == market
        ]
    return entries


def get_strategy(strategy_id: str) -> dict[str, Any] | None:
    builder = _BUILDERS.get(strategy_id)
    return builder() if builder else None
