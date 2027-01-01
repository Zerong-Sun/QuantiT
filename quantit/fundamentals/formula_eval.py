"""Tiny Excel formula evaluator for offline audit of generated workbooks."""

from __future__ import annotations

import re

CELL_RE = re.compile(r"(?:(?P<sheet>[A-Za-z][A-Za-z0-9_]*)!)?\$?(?P<col>[A-Z]+)\$?(?P<row>[0-9]+)")
TOKEN_RE = re.compile(
    r"\s*(?:(?P<num>[0-9]*\.?[0-9]+)|(?P<cell>(?:[A-Za-z][A-Za-z0-9_]*!)?\$?[A-Z]+\$?[0-9]+)|"
    r"(?P<func>SUM|IF|ABS|OR|AND)|(?P<op>[<>]=?|[=+\-*/^(),:]))"
)


class FormulaError(ValueError):
    pass


def _col_index(col: str) -> int:
    n = 0
    for ch in col:
        n = n * 26 + (ord(ch) - 64)
    return n


class Evaluator:
    def __init__(self, sheets: dict[str, dict[str, object]]):
        self.sheets = sheets
        self.cache: dict[tuple[str, str], float] = {}
        self.stack: set[tuple[str, str]] = set()

    def cell(self, sheet: str, addr: str) -> float:
        key = (sheet, addr)
        if key in self.cache:
            return self.cache[key]
        if key in self.stack:
            raise FormulaError(f"circular {sheet}!{addr}")
        raw = (self.sheets.get(sheet) or {}).get(addr)
        if raw is None or raw == "":
            return 0.0
        if isinstance(raw, (int, float)):
            return float(raw)
        text = str(raw)
        if text.startswith("="):
            self.stack.add(key)
            saved = (getattr(self, "tokens", None), getattr(self, "pos", None), getattr(self, "sheet", None))
            try:
                value = self.expr(text[1:], sheet)
            finally:
                self.tokens, self.pos, self.sheet = saved
                self.stack.remove(key)
            self.cache[key] = value
            return value
        try:
            return float(text)
        except ValueError as exc:
            raise FormulaError(f"{sheet}!{addr} is not numeric") from exc

    def expr(self, text: str, sheet: str) -> float:
        self.tokens = self._tokenize(text)
        self.pos = 0
        self.sheet = sheet
        value = self._comparison()
        if self.pos != len(self.tokens):
            raise FormulaError(f"trailing tokens in {text}")
        return value

    def _tokenize(self, text: str) -> list[tuple[str, str]]:
        tokens = []
        i = 0
        while i < len(text):
            match = TOKEN_RE.match(text, i)
            if not match:
                raise FormulaError(f"cannot tokenize {text[i:]}")
            i = match.end()
            if match.group("num") is not None:
                tokens.append(("num", match.group("num")))
            elif match.group("cell") is not None:
                tokens.append(("cell", match.group("cell")))
            elif match.group("func") is not None:
                tokens.append(("func", match.group("func")))
            else:
                tokens.append(("op", match.group("op")))
        return tokens

    def _peek(self):
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def _eat(self, kind=None, value=None):
        tok = self._peek()
        if tok is None:
            raise FormulaError("unexpected end")
        if kind and tok[0] != kind:
            raise FormulaError(f"expected {kind}")
        if value and tok[1] != value:
            raise FormulaError(f"expected {value}")
        self.pos += 1
        return tok

    def _comparison(self) -> float:
        left = self._add()
        tok = self._peek()
        if tok and tok[0] == "op" and tok[1] in {"=", "<", ">", "<=", ">="}:
            op = self._eat()[1]
            right = self._add()
            table = {
                "=": left == right,
                "<": left < right,
                ">": left > right,
                "<=": left <= right,
                ">=": left >= right,
            }
            return 1.0 if table[op] else 0.0
        return left

    def _add(self) -> float:
        value = self._mul()
        while self._peek() and self._peek()[1] in {"+", "-"}:
            op = self._eat()[1]
            rhs = self._mul()
            value = value + rhs if op == "+" else value - rhs
        return value

    def _mul(self) -> float:
        value = self._pow()
        while self._peek() and self._peek()[1] in {"*", "/"}:
            op = self._eat()[1]
            rhs = self._pow()
            if op == "/":
                if rhs == 0:
                    raise FormulaError("#DIV/0!")
                value = value / rhs
            else:
                value = value * rhs
        return value

    def _pow(self) -> float:
        value = self._unary()
        if self._peek() and self._peek()[1] == "^":
            self._eat()
            value = value ** self._unary()
        return value

    def _unary(self) -> float:
        if self._peek() and self._peek()[1] == "-":
            self._eat()
            return -self._unary()
        if self._peek() and self._peek()[1] == "+":
            self._eat()
            return self._unary()
        return self._primary()

    def _primary(self) -> float:
        tok = self._peek()
        if tok is None:
            raise FormulaError("expected value")
        if tok[0] == "num":
            self._eat()
            return float(tok[1])
        if tok[0] == "cell":
            self._eat()
            return self._cell_token(tok[1])
        if tok[0] == "func":
            return self._func()
        if tok[1] == "(":
            self._eat()
            value = self._comparison()
            self._eat("op", ")")
            return value
        raise FormulaError(f"unexpected {tok}")

    def _cell_token(self, token: str) -> float:
        match = CELL_RE.fullmatch(token)
        if not match:
            raise FormulaError(token)
        sheet = match.group("sheet") or self.sheet
        addr = f"{match.group('col')}{match.group('row')}"
        if sheet not in self.sheets:
            raise FormulaError(f"#REF! missing sheet {sheet}")
        return self.cell(sheet, addr)

    def _func(self) -> float:
        name = self._eat("func")[1]
        self._eat("op", "(")
        if name == "SUM":
            start = self._eat("cell")[1]
            self._eat("op", ":")
            end = self._eat("cell")[1]
            self._eat("op", ")")
            return self._sum_range(start, end)
        if name == "IF":
            cond = self._comparison()
            self._eat("op", ",")
            left = self._comparison()
            self._eat("op", ",")
            right = self._comparison()
            self._eat("op", ")")
            return left if cond else right
        if name == "ABS":
            value = self._comparison()
            self._eat("op", ")")
            return abs(value)
        if name in {"OR", "AND"}:
            values = [self._comparison()]
            while self._peek() and self._peek()[1] == ",":
                self._eat()
                values.append(self._comparison())
            self._eat("op", ")")
            if name == "OR":
                return 1.0 if any(values) else 0.0
            return 1.0 if all(values) else 0.0
        raise FormulaError(name)

    def _sum_range(self, start: str, end: str) -> float:
        a = CELL_RE.fullmatch(start)
        b = CELL_RE.fullmatch(end)
        if not a or not b:
            raise FormulaError("bad range")
        sheet = a.group("sheet") or self.sheet
        total = 0.0
        for col in range(_col_index(a.group("col")), _col_index(b.group("col")) + 1):
            for row in range(int(a.group("row")), int(b.group("row")) + 1):
                addr = f"{_col_letter(col)}{row}"
                total += self.cell(sheet, addr)
        return total


def _col_letter(n: int) -> str:
    out = ""
    while n:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def workbook_maps(path) -> dict[str, dict[str, object]]:
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=False)
    sheets = {}
    for name in wb.sheetnames:
        ws = wb[name]
        cells = {}
        for row in ws.iter_rows():
            for cell in row:
                if cell.value is not None:
                    cells[cell.coordinate] = cell.value
        sheets[name] = cells
    return sheets
