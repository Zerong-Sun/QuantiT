"""Build a formula-driven three-statement and DCF workbook with openpyxl."""

from __future__ import annotations

from pathlib import Path

from quantit.fundamentals.dcf import default_assumptions
from quantit.fundamentals.earnings import earnings_comparison
from quantit.fundamentals.notes import ATTRIBUTION, CONSENSUS_MISSING, READ_ONLY_NOTE

HIST_COLS = ("B", "C", "D", "E", "F")
PROJ_COLS = ("G", "H", "I", "J", "K")


class WorkbookUnavailable(RuntimeError):
    pass


def _require_openpyxl():
    try:
        import openpyxl
        from openpyxl.comments import Comment
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except Exception as exc:
        raise WorkbookUnavailable("未安装 openpyxl，无法导出公式工作簿。") from exc
    return openpyxl, Comment, Alignment, Font, PatternFill, get_column_letter


def _input(cell, value, comment, Font, Comment):
    cell.value = None if value is None else float(value)
    cell.font = Font(color="0000FF")
    if comment:
        cell.comment = Comment(comment, "QuantiT")


def _formula(cell, formula, Font):
    cell.value = formula
    cell.font = Font(color="000000")


def _link(cell, formula, Font):
    cell.value = formula
    cell.font = Font(color="008000")


def build_workbook(snapshot: dict, path: str | Path, assumptions: dict | None = None) -> Path:
    openpyxl, Comment, Alignment, Font, PatternFill, get_column_letter = _require_openpyxl()
    assumptions = assumptions or default_assumptions(snapshot)
    earnings = earnings_comparison(snapshot)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()

    header_fill = PatternFill("solid", fgColor="1F4E79")
    header_font = Font(color="FFFFFF", bold=True)
    section_fill = PatternFill("solid", fgColor="D9E1F2")
    check_fill = PatternFill("solid", fgColor="BDD7EE")

    cover = wb.active
    cover.title = "Cover"
    filing = snapshot.get("filing") or {}
    cover["A1"] = f"{snapshot.get('ticker')} {snapshot.get('company')}"
    cover["A2"] = READ_ONLY_NOTE
    cover["A3"] = ATTRIBUTION
    cover["A5"] = "Form"
    cover["B5"] = filing.get("form")
    cover["A6"] = "Period"
    cover["B6"] = filing.get("period")
    cover["A7"] = "Filing date"
    cover["B7"] = filing.get("filing_date")
    cover["A8"] = "EDGAR"
    cover["B8"] = filing.get("edgar_url")
    cover["A9"] = "Source"
    cover["B9"] = snapshot.get("source")
    cover["A11"] = CONSENSUS_MISSING

    assumptions_ws = wb.create_sheet("Assumptions")
    assumptions_ws["A1"] = "Assumptions"
    assumptions_ws["A1"].font = header_font
    assumptions_ws["A1"].fill = header_fill
    rows = [
        (3, "risk_free", assumptions["risk_free"], "Default research assumption, not a live Treasury quote."),
        (4, "beta", assumptions["beta"], "Default beta assumption."),
        (5, "erp", assumptions["erp"], "Default equity risk premium."),
        (7, "pretax_cost_debt", assumptions["pretax_cost_debt"], "Interest / debt when both exist; otherwise 5%."),
        (8, "tax_rate", assumptions["tax_rate"], "Latest tax / EBT, clipped to [0, 35%]."),
        (10, "book_equity", assumptions["book_equity"], "Latest book equity from the filing."),
        (11, "total_debt", assumptions["total_debt"], "Latest long-term debt from the filing."),
        (12, "cash", assumptions["cash"], "Latest cash from the filing."),
        (15, "terminal_growth", assumptions["terminal_growth"], "Default terminal growth."),
        (16, "shares", assumptions.get("shares"), "Diluted or outstanding shares from the filing, if present."),
        (18, "ebit_margin", assumptions["ebit_margin"], "Latest EBIT / revenue."),
        (19, "da_pct", assumptions["da_pct"], "Latest D&A / revenue."),
        (20, "capex_pct", assumptions["capex_pct"], "Latest capex / revenue."),
        (21, "nwc_pct", assumptions["nwc_pct"], "NWC investment as % of revenue change."),
    ]
    labels = {
        3: "Risk-free rate", 4: "Beta", 5: "Equity risk premium", 6: "Cost of equity",
        7: "Pretax cost of debt", 8: "Tax rate", 9: "After-tax cost of debt",
        10: "Book equity", 11: "Total debt", 12: "Cash", 13: "Net debt", 14: "WACC",
        15: "Terminal growth", 16: "Shares", 17: "Last revenue", 18: "EBIT margin",
        19: "D&A % revenue", 20: "Capex % revenue", 21: "NWC % delta revenue",
    }
    for row, label in labels.items():
        assumptions_ws[f"A{row}"] = label
    for row, _key, value, note in rows:
        _input(assumptions_ws[f"B{row}"], value, f"Source: {note}", Font, Comment)
    _formula(assumptions_ws["B6"], "=B3+B4*B5", Font)
    _formula(assumptions_ws["B9"], "=B7*(1-B8)", Font)
    _formula(assumptions_ws["B13"], "=B11-B12", Font)
    _formula(assumptions_ws["B14"], "=IF(B13<=0,B6,B6*B10/(B10+B13)+B9*B13/(B10+B13))", Font)
    periods = list(snapshot.get("periods") or [])
    last_hist_col = HIST_COLS[len(periods) - 1]
    _link(assumptions_ws["B17"], f"=IS!{last_hist_col}5", Font)
    for i, growth in enumerate(assumptions["growth"]):
        assumptions_ws[f"A{22+i}"] = f"Growth Y{i+1}"
        _input(assumptions_ws[f"B{22+i}"], growth, "Fade path from latest historical growth.", Font, Comment)

    income = snapshot.get("income") or {}
    balance = snapshot.get("balance") or {}
    cashflow = snapshot.get("cashflow") or {}

    def write_headers(ws, title):
        ws["A1"] = title
        ws["A1"].font = header_font
        ws["A1"].fill = header_fill
        ws["A4"] = "Line"
        for i, period in enumerate(periods):
            cell = ws[f"{HIST_COLS[i]}4"]
            cell.value = f"{period}A"
            cell.fill = section_fill
        for i, col in enumerate(PROJ_COLS):
            cell = ws[f"{col}4"]
            cell.value = f"Y{i+1}E"
            cell.fill = section_fill

    # Income statement
    ist = wb.create_sheet("IS")
    write_headers(ist, "Income Statement")
    is_labels = {
        5: "Revenue", 6: "COGS", 7: "Gross profit", 8: "Operating expenses", 9: "EBIT",
        10: "D&A", 11: "EBITDA", 12: "Interest", 13: "EBT", 14: "Tax", 15: "Net income",
        16: "Gross margin", 17: "EBIT margin",
    }
    for row, label in is_labels.items():
        ist[f"A{row}"] = label
    source = f"Source: {filing.get('form')} {filing.get('period')} {filing.get('edgar_url')}"
    for i, col in enumerate(HIST_COLS[:len(periods)]):
        _input(ist[f"{col}5"], (income.get("revenue") or [None])[i], source, Font, Comment)
        _input(ist[f"{col}6"], (income.get("cogs") or [None])[i], source, Font, Comment)
        _formula(ist[f"{col}7"], f"={col}5-{col}6", Font)
        _input(ist[f"{col}8"], (income.get("opex") or [None])[i], source, Font, Comment)
        _formula(ist[f"{col}9"], f"={col}7-{col}8", Font)
        _input(ist[f"{col}10"], (income.get("da") or [None])[i], source, Font, Comment)
        _formula(ist[f"{col}11"], f"={col}9+{col}10", Font)
        _input(ist[f"{col}12"], (income.get("interest") or [None])[i], source, Font, Comment)
        _formula(ist[f"{col}13"], f"={col}9-{col}12", Font)
        _input(ist[f"{col}14"], (income.get("tax") or [None])[i], source, Font, Comment)
        _formula(ist[f"{col}15"], f"={col}13-{col}14", Font)
        _formula(ist[f"{col}16"], f"=IF({col}5=0,0,{col}7/{col}5)", Font)
        _formula(ist[f"{col}17"], f"=IF({col}5=0,0,{col}9/{col}5)", Font)
    for i, col in enumerate(PROJ_COLS):
        prev = last_hist_col if i == 0 else PROJ_COLS[i - 1]
        _link(ist[f"{col}5"], f"={prev}5*(1+Assumptions!$B${22+i})", Font)
        _formula(ist[f"{col}9"], f"={col}5*Assumptions!$B$18", Font)
        _formula(ist[f"{col}10"], f"={col}5*Assumptions!$B$19", Font)
        _formula(ist[f"{col}11"], f"={col}9+{col}10", Font)
        _formula(ist[f"{col}17"], f"=IF({col}5=0,0,{col}9/{col}5)", Font)

    # Balance sheet
    bs = wb.create_sheet("BS")
    write_headers(bs, "Balance Sheet")
    bs_labels = {
        5: "Cash", 6: "Receivables", 7: "Inventory", 8: "Other current assets", 9: "Current assets",
        10: "PPE", 11: "Other noncurrent assets", 12: "Total assets", 13: "Payables",
        14: "Other current liabilities", 15: "Current liabilities", 16: "Long-term debt",
        17: "Other liabilities", 18: "Total liabilities", 19: "Equity", 20: "Liabilities + equity",
        21: "Retained earnings", 22: "Balance gap",
    }
    for row, label in bs_labels.items():
        bs[f"A{row}"] = label
    for i, col in enumerate(HIST_COLS[:len(periods)]):
        for row, key in (
            (5, "cash"), (6, "receivables"), (7, "inventory"), (8, "other_current_assets"),
            (10, "ppe"), (11, "other_noncurrent_assets"), (13, "payables"),
            (14, "other_current_liabilities"), (16, "long_term_debt"), (17, "other_liabilities"),
            (19, "equity"), (21, "retained_earnings"),
        ):
            _input(bs[f"{col}{row}"], (balance.get(key) or [None])[i], source, Font, Comment)
        _formula(bs[f"{col}9"], f"={col}5+{col}6+{col}7+{col}8", Font)
        _formula(bs[f"{col}12"], f"={col}9+{col}10+{col}11", Font)
        _formula(bs[f"{col}15"], f"={col}13+{col}14", Font)
        _formula(bs[f"{col}18"], f"={col}15+{col}16+{col}17", Font)
        _formula(bs[f"{col}20"], f"={col}18+{col}19", Font)
        _formula(bs[f"{col}22"], f"={col}12-{col}20", Font)

    # Cash flow
    cf = wb.create_sheet("CF")
    write_headers(cf, "Cash Flow")
    cf_labels = {
        5: "Net income", 6: "D&A", 7: "CFO", 8: "Capex", 9: "CFI", 10: "CFF",
        11: "Net change in cash", 12: "Beginning cash", 13: "Ending cash", 14: "Cash tie-out gap",
    }
    for row, label in cf_labels.items():
        cf[f"A{row}"] = label
    for i, col in enumerate(HIST_COLS[:len(periods)]):
        _link(cf[f"{col}5"], f"=IS!{col}15", Font)
        _link(cf[f"{col}6"], f"=IS!{col}10", Font)
        _input(cf[f"{col}7"], (cashflow.get("cfo") or [None])[i], source, Font, Comment)
        _input(cf[f"{col}8"], (cashflow.get("capex") or [None])[i], source, Font, Comment)
        _input(cf[f"{col}9"], (cashflow.get("cfi") or [None])[i], source, Font, Comment)
        _input(cf[f"{col}10"], (cashflow.get("cff") or [None])[i], source, Font, Comment)
        _formula(cf[f"{col}11"], f"={col}7+{col}9+{col}10", Font)
        _input(cf[f"{col}12"], (cashflow.get("beginning_cash") or [None])[i], source, Font, Comment)
        _formula(cf[f"{col}13"], f"={col}12+{col}11", Font)
        _formula(cf[f"{col}14"], f"={col}13-BS!{col}5", Font)

    # DCF
    dcf = wb.create_sheet("DCF")
    dcf["A1"] = "DCF"
    dcf["A1"].font = header_font
    dcf["A1"].fill = header_fill
    dcf["A3"] = "WACC"
    _link(dcf["B3"], "=Assumptions!B14", Font)
    dcf["A4"] = "Terminal growth"
    _link(dcf["B4"], "=Assumptions!B15", Font)
    labels = {
        6: "Revenue", 7: "EBIT", 8: "Tax", 9: "NOPAT", 10: "D&A", 11: "Capex",
        12: "Delta NWC", 13: "UFCF", 14: "Period", 15: "Discount factor", 16: "PV of UFCF",
    }
    for row, label in labels.items():
        dcf[f"A{row}"] = label
    for i, col in enumerate(PROJ_COLS):
        dcf[f"{col}5"] = f"Y{i+1}E"
        _link(dcf[f"{col}6"], f"=IS!{col}5", Font)
        _link(dcf[f"{col}7"], f"=IS!{col}9", Font)
        _formula(dcf[f"{col}8"], f"=IF({col}7>0,{col}7*Assumptions!$B$8,0)", Font)
        _formula(dcf[f"{col}9"], f"={col}7-{col}8", Font)
        _link(dcf[f"{col}10"], f"=IS!{col}10", Font)
        _formula(dcf[f"{col}11"], f"={col}6*Assumptions!$B$20", Font)
        prev_rev = f"IS!{last_hist_col}5" if i == 0 else f"{PROJ_COLS[i-1]}6"
        _formula(dcf[f"{col}12"], f"=({col}6-{prev_rev})*Assumptions!$B$21", Font)
        _formula(dcf[f"{col}13"], f"={col}9+{col}10-{col}11-{col}12", Font)
        _input(dcf[f"{col}14"], i + 0.5, "Mid-year convention period.", Font, Comment)
        _formula(dcf[f"{col}15"], f"=1/(1+$B$3)^{col}14", Font)
        _formula(dcf[f"{col}16"], f"={col}13*{col}15", Font)
    dcf["A18"] = "Sum PV of explicit FCF"
    _formula(dcf["B18"], "=SUM(G16:K16)", Font)
    dcf["A19"] = "Terminal FCF"
    _formula(dcf["B19"], "=K13*(1+$B$4)", Font)
    dcf["A20"] = "Terminal value"
    _formula(dcf["B20"], "=IF(B3<=B4,0,B19/(B3-B4))", Font)
    dcf["A21"] = "PV of terminal value"
    _formula(dcf["B21"], "=B20/(1+$B$3)^4.5", Font)
    dcf["A22"] = "Enterprise value"
    _formula(dcf["B22"], "=B18+B21", Font)
    dcf["A23"] = "Net debt"
    _link(dcf["B23"], "=Assumptions!B13", Font)
    dcf["A24"] = "Equity value"
    _formula(dcf["B24"], "=B22-B23", Font)
    dcf["A25"] = "Shares"
    _link(dcf["B25"], "=Assumptions!B16", Font)
    dcf["A26"] = "Implied price"
    _formula(dcf["B26"], "=IF(B25=0,0,B24/B25)", Font)
    dcf["A27"] = "TV share of EV"
    _formula(dcf["B27"], "=IF(B22=0,0,B21/B22)", Font)

    # Sensitivity: WACC vs terminal growth, 5x5, center = base. UFCF independent of WACC.
    dcf["A29"] = "Sensitivity: implied price vs WACC (rows) and terminal g (columns)"
    wacc_offsets = (-0.02, -0.01, 0.0, 0.01, 0.02)
    g_offsets = (-0.01, -0.005, 0.0, 0.005, 0.01)
    dcf["A30"] = "WACC \\ g"
    for j, g_off in enumerate(g_offsets):
        col = get_column_letter(2 + j)
        _formula(dcf[f"{col}30"], f"=$B$4+({g_off})", Font)
    for i, w_off in enumerate(wacc_offsets):
        row = 31 + i
        _formula(dcf[f"A{row}"], f"=$B$3+({w_off})", Font)
        for j, g_off in enumerate(g_offsets):
            col = get_column_letter(2 + j)
            # Recompute PV of UFCFs and TV at shocked WACC/g. Periods stay mid-year.
            parts = [
                f"G13/(1+$A{row})^G14",
                f"H13/(1+$A{row})^H14",
                f"I13/(1+$A{row})^I14",
                f"J13/(1+$A{row})^J14",
                f"K13/(1+$A{row})^K14",
            ]
            tv = f"(K13*(1+{col}$30)/($A{row}-{col}$30))/(1+$A{row})^4.5"
            formula = f"=IF(OR($A{row}<={col}$30,$B$25=0),0,(({('+'.join(parts))}+{tv})-$B$23)/$B$25)"
            _formula(dcf[f"{col}{row}"], formula, Font)
            if w_off == 0 and g_off == 0:
                dcf[f"{col}{row}"].fill = check_fill
                dcf[f"{col}{row}"].font = Font(bold=True)

    # Earnings
    earn = wb.create_sheet("Earnings")
    earn["A1"] = "Earnings comparison"
    earn["A2"] = earnings["consensus_note"]
    earn["A4"] = "Metric"
    earn["B4"] = "Latest actual"
    earn["C4"] = "Prior actual"
    earn["D4"] = "YoY"
    earn["E4"] = "Consensus"
    earn["F4"] = "Beat/miss"
    for i, row in enumerate(earnings["rows"], start=5):
        earn[f"A{i}"] = row["label"]
        if row["metric"] == "revenue":
            _link(earn[f"B{i}"], f"=IS!{last_hist_col}5", Font)
            prior_col = HIST_COLS[len(periods) - 2] if len(periods) >= 2 else last_hist_col
            _link(earn[f"C{i}"], f"=IS!{prior_col}5", Font)
        elif row["metric"] == "net_income":
            _link(earn[f"B{i}"], f"=IS!{last_hist_col}15", Font)
            prior_col = HIST_COLS[len(periods) - 2] if len(periods) >= 2 else last_hist_col
            _link(earn[f"C{i}"], f"=IS!{prior_col}15", Font)
        else:
            _link(earn[f"B{i}"], f"=IS!{last_hist_col}10", Font)
            prior_col = HIST_COLS[len(periods) - 2] if len(periods) >= 2 else last_hist_col
            _link(earn[f"C{i}"], f"=IS!{prior_col}10", Font)
        _formula(earn[f"D{i}"], f"=IF(C{i}=0,0,B{i}/C{i}-1)", Font)
        earn[f"E{i}"] = None
        earn[f"F{i}"] = None

    # Audit
    audit = wb.create_sheet("Audit")
    audit["A1"] = "Audit"
    audit["A1"].font = header_font
    audit["A1"].fill = header_fill
    audit["A3"] = "Check"
    audit["B3"] = "Result"
    audit["C3"] = "Gap"
    audit["A4"] = "BS balance latest"
    _formula(audit["C4"], f"=BS!{last_hist_col}22", Font)
    _formula(audit["B4"], '=IF(ABS(C4)<0.01,"PASS","FAIL")', Font)
    audit["A5"] = "Cash tie-out latest"
    _formula(audit["C5"], f"=CF!{last_hist_col}14", Font)
    _formula(audit["B5"], '=IF(ABS(C5)<0.01,"PASS","FAIL")', Font)
    audit["A6"] = "NI link latest"
    _formula(audit["C6"], f"=CF!{last_hist_col}5-IS!{last_hist_col}15", Font)
    _formula(audit["B6"], '=IF(ABS(C6)<0.01,"PASS","FAIL")', Font)
    audit["A7"] = "D&A link latest"
    _formula(audit["C7"], f"=CF!{last_hist_col}6-IS!{last_hist_col}10", Font)
    _formula(audit["B7"], '=IF(ABS(C7)<0.01,"PASS","FAIL")', Font)
    audit["A8"] = "WACC > terminal g"
    _formula(audit["B8"], '=IF(DCF!B3>DCF!B4,"PASS","FAIL")', Font)
    audit["A10"] = "Broken-link / formula-error scan is also run in Python against this workbook."
    audit["A11"] = "PASS/FAIL cells are formulas. Historical plugs stay inputs."

    for ws in wb.worksheets:
        ws.column_dimensions["A"].width = 36
        for col in range(2, 12):
            ws.column_dimensions[get_column_letter(col)].width = 16
        ws.freeze_panes = "B5"
        ws.sheet_view.showGridLines = True
        for row in ws.iter_rows():
            for cell in row:
                cell.alignment = Alignment(vertical="center")

    wb.save(path)
    return path
