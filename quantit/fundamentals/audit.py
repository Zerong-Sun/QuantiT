"""Audit historical statements and generated workbook formulas."""

from __future__ import annotations

from quantit.fundamentals.formula_eval import Evaluator, FormulaError, workbook_maps

ERROR_TOKENS = ("#REF!", "#VALUE!", "#N/A", "#DIV/0!", "#NAME?", "#NULL!")
DERIVED_FORMULA_CELLS = {
    "IS": ["B7", "B9", "B11", "B15", "G5", "G9"],
    "BS": ["B9", "B12", "B18", "B22"],
    "CF": ["B5", "B11", "B13", "B14"],
    "DCF": ["B18", "B20", "B22", "B26", "G13", "D33"],
    "Assumptions": ["B6", "B14", "B17"],
    "Audit": ["B4", "C4", "B5"],
}


def _n(values, i):
    if not values or i >= len(values) or values[i] is None:
        return None
    return float(values[i])


def audit_snapshot(snapshot: dict) -> dict:
    periods = snapshot.get("periods") or []
    balance = snapshot.get("balance") or {}
    cashflow = snapshot.get("cashflow") or {}
    income = snapshot.get("income") or {}
    findings = []
    bs_ok = True
    cash_ok = True
    for i, period in enumerate(periods):
        assets = sum(_n(balance.get(k), i) or 0.0 for k in (
            "cash", "receivables", "inventory", "other_current_assets", "ppe", "other_noncurrent_assets"
        ))
        liab_eq = sum(_n(balance.get(k), i) or 0.0 for k in (
            "payables", "other_current_liabilities", "long_term_debt", "other_liabilities", "equity"
        ))
        gap = assets - liab_eq
        if abs(gap) >= 0.01:
            bs_ok = False
            findings.append({
                "severity": "critical",
                "category": "bs_balance",
                "period": period,
                "issue": f"资产与负债权益差额 {gap:.4f}",
            })
        begin = _n(cashflow.get("beginning_cash"), i)
        cfo = _n(cashflow.get("cfo"), i)
        cfi = _n(cashflow.get("cfi"), i)
        cff = _n(cashflow.get("cff"), i)
        cash = _n(balance.get("cash"), i)
        if None not in (begin, cfo, cfi, cff, cash):
            ending = begin + cfo + cfi + cff
            gap = ending - cash
            if abs(gap) >= 0.01:
                cash_ok = False
                findings.append({
                    "severity": "critical",
                    "category": "cash_tie_out",
                    "period": period,
                    "issue": f"期末现金与资产负债表差额 {gap:.4f}",
                })
        ni = _n(income.get("net_income"), i)
        ebt_tax = None
        # Informational: reported NI vs derived later in workbook.
        if ni is None:
            findings.append({
                "severity": "warning",
                "category": "missing",
                "period": period,
                "issue": "缺少净利润，不补造。",
            })
    return {
        "ok": bs_ok and cash_ok and not any(f["severity"] == "critical" for f in findings),
        "bs_balanced": bs_ok,
        "cash_tied": cash_ok,
        "findings": findings,
        "formula_errors": [],
        "broken_links": [],
    }


def audit_workbook(path) -> dict:
    try:
        sheets = workbook_maps(path)
    except Exception as exc:
        return {
            "ok": False,
            "findings": [{"severity": "critical", "category": "workbook", "issue": str(exc)}],
            "formula_errors": [str(exc)],
            "broken_links": [],
            "derived_hardcoded": [],
        }
    findings = []
    formula_errors = []
    broken = []
    hardcoded = []
    sheet_names = set(sheets)
    for sheet, cells in sheets.items():
        for addr, value in cells.items():
            text = str(value)
            for token in ERROR_TOKENS:
                if token in text:
                    formula_errors.append(f"{sheet}!{addr} {token}")
            if isinstance(value, str) and value.startswith("="):
                for name in list(sheet_names) + ["FactSet", "Bloomberg"]:
                    pass
                # Detect references to missing sheets.
                import re
                for match in re.finditer(r"([A-Za-z][A-Za-z0-9_]*)!", text):
                    ref = match.group(1)
                    if ref not in sheet_names:
                        broken.append(f"{sheet}!{addr} -> {ref}")
    for sheet, addrs in DERIVED_FORMULA_CELLS.items():
        cells = sheets.get(sheet) or {}
        for addr in addrs:
            value = cells.get(addr)
            if not (isinstance(value, str) and str(value).startswith("=")):
                hardcoded.append(f"{sheet}!{addr}")
    evaluator = Evaluator(sheets)
    bs_gap = cash_gap = None
    try:
        bs_gap = evaluator.cell("Audit", "C4")
        cash_gap = evaluator.cell("Audit", "C5")
        implied = evaluator.cell("DCF", "B26")
        center = evaluator.cell("DCF", "D33")
        if implied and abs(center - implied) > 1e-4:
            findings.append({
                "severity": "warning",
                "category": "sensitivity",
                "issue": f"敏感性中心格 {center:.6f} 与基准隐含价格 {implied:.6f} 不一致",
            })
    except FormulaError as exc:
        formula_errors.append(str(exc))
    if bs_gap is not None and abs(bs_gap) >= 0.01:
        findings.append({"severity": "critical", "category": "bs_balance", "issue": f"工作簿资产负债差额 {bs_gap:.4f}"})
    if cash_gap is not None and abs(cash_gap) >= 0.01:
        findings.append({"severity": "critical", "category": "cash_tie_out", "issue": f"工作簿现金勾稽差额 {cash_gap:.4f}"})
    if formula_errors:
        findings.append({"severity": "critical", "category": "formula_error", "issue": "; ".join(formula_errors[:8])})
    if broken:
        findings.append({"severity": "critical", "category": "broken_link", "issue": "; ".join(broken[:8])})
    if hardcoded:
        findings.append({"severity": "critical", "category": "hardcoded", "issue": "推导单元格不是公式: " + ", ".join(hardcoded)})
    ok = not any(item["severity"] == "critical" for item in findings)
    return {
        "ok": ok,
        "bs_balanced": bs_gap is not None and abs(bs_gap) < 0.01,
        "cash_tied": cash_gap is not None and abs(cash_gap) < 0.01,
        "findings": findings,
        "formula_errors": formula_errors,
        "broken_links": broken,
        "derived_hardcoded": hardcoded,
        "bs_gap": bs_gap,
        "cash_gap": cash_gap,
    }
