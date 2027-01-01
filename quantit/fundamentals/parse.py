"""Parse canonical fixtures and SEC companyfacts into a three-statement snapshot."""

from __future__ import annotations

from copy import deepcopy

INCOME_INPUTS = ("revenue", "cogs", "opex", "da", "interest", "tax", "net_income")
BALANCE_INPUTS = (
    "cash", "receivables", "inventory", "other_current_assets", "ppe", "other_noncurrent_assets",
    "payables", "other_current_liabilities", "long_term_debt", "other_liabilities",
    "equity", "retained_earnings",
)
CASHFLOW_INPUTS = ("cfo", "capex", "cfi", "cff", "beginning_cash")

CONCEPTS = {
    "revenue": ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet"),
    "cogs": ("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"),
    "opex": ("OperatingExpenses", "OperatingCostsAndExpenses"),
    "da": ("DepreciationDepletionAndAmortization", "DepreciationAndAmortization", "Depreciation"),
    "interest": ("InterestExpense", "InterestExpenseDebt"),
    "tax": ("IncomeTaxExpenseBenefit",),
    "net_income": ("NetIncomeLoss", "ProfitLoss"),
    "cash": ("CashAndCashEquivalentsAtCarryingValue", "Cash"),
    "receivables": ("AccountsReceivableNetCurrent", "ReceivablesNetCurrent"),
    "inventory": ("InventoryNet",),
    "current_assets": ("AssetsCurrent",),
    "ppe": ("PropertyPlantAndEquipmentNet",),
    "assets": ("Assets",),
    "payables": ("AccountsPayableCurrent", "AccountsPayableTradeCurrent"),
    "current_liabilities": ("LiabilitiesCurrent",),
    "long_term_debt": ("LongTermDebtNoncurrent", "LongTermDebt"),
    "liabilities": ("Liabilities",),
    "equity": ("StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"),
    "retained_earnings": ("RetainedEarningsAccumulatedDeficit",),
    "cfo": ("NetCashProvidedByUsedInOperatingActivities",),
    "capex": ("PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"),
    "cfi": ("NetCashProvidedByUsedInInvestingActivities",),
    "cff": ("NetCashProvidedByUsedInFinancingActivities",),
}


def _as_float_list(values, n: int) -> list[float | None]:
    out: list[float | None] = []
    seq = list(values or [])
    for i in range(n):
        if i >= len(seq) or seq[i] is None:
            out.append(None)
        else:
            out.append(float(seq[i]))
    return out


def normalize_snapshot(payload: dict) -> dict:
    periods = [str(p) for p in (payload.get("periods") or [])]
    if not periods:
        raise ValueError("snapshot missing periods")
    n = len(periods)
    income = {key: _as_float_list((payload.get("income") or {}).get(key), n) for key in INCOME_INPUTS}
    balance = {key: _as_float_list((payload.get("balance") or {}).get(key), n) for key in BALANCE_INPUTS}
    cashflow = {key: _as_float_list((payload.get("cashflow") or {}).get(key), n) for key in CASHFLOW_INPUTS}
    filing = dict(payload.get("filing") or {})
    snapshot = {
        "ticker": str(payload.get("ticker") or "").upper(),
        "cik": str(payload.get("cik") or ""),
        "company": payload.get("company") or "",
        "market": payload.get("market") or "US",
        "currency": payload.get("currency") or "USD",
        "scale": payload.get("scale") or 1,
        "source": payload.get("source") or "unknown",
        "filing": {
            "form": filing.get("form") or "",
            "period": filing.get("period") or periods[-1],
            "filing_date": filing.get("filing_date"),
            "accession": filing.get("accession") or "",
            "edgar_url": filing.get("edgar_url") or "",
        },
        "periods": periods,
        "shares": None if payload.get("shares") is None else float(payload["shares"]),
        "income": income,
        "balance": balance,
        "cashflow": cashflow,
        "thirteenf": list(payload.get("thirteenf") or []),
        "insiders": list(payload.get("insiders") or []),
        "notes": list(payload.get("notes") or []),
    }
    return snapshot


def _annual_points(concept: dict | None) -> dict[str, dict]:
    if not concept:
        return {}
    units = concept.get("units") or {}
    series = units.get("USD") or units.get("shares") or next(iter(units.values()), [])
    chosen: dict[str, dict] = {}
    for item in series or []:
        form = str(item.get("form") or "")
        fp = str(item.get("fp") or "")
        if form not in {"10-K", "10-K/A"} or fp not in {"FY", ""}:
            continue
        end = str(item.get("end") or "")
        if not end:
            continue
        prev = chosen.get(end)
        if prev is None or str(item.get("filed") or "") >= str(prev.get("filed") or ""):
            chosen[end] = item
    return chosen


def _pick_concept(facts_ns: dict, names: tuple[str, ...]) -> dict | None:
    for name in names:
        if name in facts_ns:
            return facts_ns[name]
    return None


def _values_for(points: dict[str, dict], periods: list[str], *, capex: bool = False) -> list[float | None]:
    out = []
    for period in periods:
        item = points.get(period)
        if item is None or item.get("val") is None:
            out.append(None)
            continue
        value = float(item["val"])
        if capex and value > 0:
            value = -value
        out.append(value)
    return out


def latest_filing_from_submissions(submissions: dict, forms: tuple[str, ...] = ("10-K", "10-Q", "10-K/A", "10-Q/A")) -> dict | None:
    recent = ((submissions or {}).get("filings") or {}).get("recent") or {}
    forms_list = recent.get("form") or []
    best = None
    cik = str(submissions.get("cik") or "").lstrip("0") or "0"
    for i, form in enumerate(forms_list):
        if form not in forms:
            continue
        filed = (recent.get("filingDate") or [None])[i] if i < len(recent.get("filingDate") or []) else None
        accession = (recent.get("accessionNumber") or [""])[i] if i < len(recent.get("accessionNumber") or []) else ""
        period = (recent.get("reportDate") or [None])[i] if i < len(recent.get("reportDate") or []) else None
        primary = (recent.get("primaryDocument") or [""])[i] if i < len(recent.get("primaryDocument") or []) else ""
        accn_path = accession.replace("-", "")
        url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn_path}/{primary}" if accession and primary else ""
        candidate = {
            "form": form,
            "period": period,
            "filing_date": filed,
            "accession": accession,
            "edgar_url": url,
        }
        if best is None or str(filed or "") > str(best.get("filing_date") or ""):
            best = candidate
    return best


def related_filings(submissions: dict, form_prefix: str, limit: int = 5) -> list[dict]:
    recent = ((submissions or {}).get("filings") or {}).get("recent") or {}
    cik = str(submissions.get("cik") or "").lstrip("0") or "0"
    rows = []
    for i, form in enumerate(recent.get("form") or []):
        if not str(form).startswith(form_prefix) and str(form) != form_prefix:
            if form_prefix == "4" and str(form) not in {"4", "4/A"}:
                continue
            if form_prefix != "4":
                continue
        accession = (recent.get("accessionNumber") or [""])[i]
        filed = (recent.get("filingDate") or [None])[i]
        primary = (recent.get("primaryDocument") or [""])[i]
        accn_path = str(accession).replace("-", "")
        rows.append({
            "form": form,
            "filing_date": filed,
            "accession": accession,
            "edgar_url": f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn_path}/{primary}" if accession and primary else "",
        })
        if len(rows) >= limit:
            break
    return rows


def parse_companyfacts(facts: dict, submissions: dict | None, ticker: str) -> dict:
    us_gaap = ((facts.get("facts") or {}).get("us-gaap") or {})
    dei = ((facts.get("facts") or {}).get("dei") or {})
    revenue_points = _annual_points(_pick_concept(us_gaap, CONCEPTS["revenue"]))
    periods = sorted(revenue_points)[-5:]
    if not periods:
        assets = _annual_points(_pick_concept(us_gaap, CONCEPTS["assets"]))
        periods = sorted(assets)[-5:]
    if not periods:
        raise ValueError("companyfacts 中没有可用的年度报表事实")

    def series(key: str, *, capex: bool = False, ns: dict | None = None) -> list[float | None]:
        points = _annual_points(_pick_concept(ns or us_gaap, CONCEPTS[key]))
        return _values_for(points, periods, capex=capex)

    income = {key: series(key) for key in ("revenue", "cogs", "opex", "da", "interest", "tax", "net_income")}
    cash = series("cash")
    receivables = series("receivables")
    inventory = series("inventory")
    current_assets = series("current_assets")
    ppe = series("ppe")
    assets = series("assets")
    payables = series("payables")
    current_liabilities = series("current_liabilities")
    ltd = series("long_term_debt")
    liabilities = series("liabilities")
    equity = series("equity")
    retained = series("retained_earnings")

    other_ca, other_nca, other_cl, other_liab = [], [], [], []
    for i in range(len(periods)):
        ca = current_assets[i]
        known_ca = sum(v or 0.0 for v in (cash[i], receivables[i], inventory[i]))
        other_ca.append(None if ca is None else ca - known_ca)
        cl = current_liabilities[i]
        other_cl.append(None if cl is None else cl - (payables[i] or 0.0))
        liab = liabilities[i]
        other_liab.append(None if liab is None else liab - (cl or 0.0) - (ltd[i] or 0.0))
        if ppe[i] is None and assets[i] is not None and ca is not None:
            ppe[i] = assets[i] - ca
        if assets[i] is None or ca is None:
            other_nca.append(None)
        else:
            other_nca.append(assets[i] - ca - (ppe[i] or 0.0))

    shares = None
    share_points = _annual_points(_pick_concept(dei, ("EntityCommonStockSharesOutstanding",)))
    if periods and periods[-1] in share_points:
        shares = float(share_points[periods[-1]]["val"])
    elif share_points:
        last = sorted(share_points)[-1]
        shares = float(share_points[last]["val"])

    filing = latest_filing_from_submissions(submissions or {}) or {
        "form": "10-K",
        "period": periods[-1],
        "filing_date": revenue_points.get(periods[-1], {}).get("filed"),
        "accession": revenue_points.get(periods[-1], {}).get("accn") or "",
        "edgar_url": "",
    }
    cik = str(facts.get("cik") or (submissions or {}).get("cik") or "")
    snapshot = {
        "ticker": ticker.upper(),
        "cik": cik,
        "company": facts.get("entityName") or (submissions or {}).get("name") or "",
        "market": "US",
        "currency": "USD",
        "scale": 1,
        "source": "sec-companyfacts",
        "filing": filing,
        "periods": periods,
        "shares": shares,
        "income": income,
        "balance": {
            "cash": cash,
            "receivables": receivables,
            "inventory": inventory,
            "other_current_assets": other_ca,
            "ppe": ppe,
            "other_noncurrent_assets": other_nca,
            "payables": payables,
            "other_current_liabilities": other_cl,
            "long_term_debt": ltd,
            "other_liabilities": other_liab,
            "equity": equity,
            "retained_earnings": retained,
        },
        "cashflow": {
            "cfo": series("cfo"),
            "capex": series("capex", capex=True),
            "cfi": series("cfi"),
            "cff": series("cff"),
            "beginning_cash": [None] + cash[:-1],
        },
        "thirteenf": related_filings(submissions or {}, "13F", limit=5),
        "insiders": related_filings(submissions or {}, "4", limit=5),
        "notes": ["年度数字来自 SEC companyfacts 的 10-K 事实。缺失科目保持为空，不补造。"],
    }
    return normalize_snapshot(snapshot)


def clone_snapshot(snapshot: dict) -> dict:
    return deepcopy(snapshot)
