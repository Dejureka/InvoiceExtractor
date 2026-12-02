"""Write CustomsExtract_Result.xlsx (Summary + Lines). Never touches the invoice Result."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

from invoice_extractor.customs.extract import CustomsDeclaration
from invoice_extractor.customs.schema import HEADER_FIELDS, LINE_FIELDS

SUMMARY_SHEET = "Summary"
LINES_SHEET = "Lines"

SUMMARY_COLUMNS = (
    [("source", "來源檔")]
    + list(HEADER_FIELDS)
    + [("line_count", "項數"), ("incoterm", "incoterm"), ("currency", "Currency"),
       ("uncertain", "需確認")]
)
LINES_COLUMNS = [("source", "來源檔"), ("declaration_no", "報單號碼")] + list(LINE_FIELDS)


_ITEM_FLAG = re.compile(r"^ITEM (?P<n>[0-9]+):\s*(?P<kind>.+?)(?:\s*=\s*.*)?$")


def _ranges(nums: list[int]) -> str:
    """[1,2,3,5,7,8] -> '1-3,5,7-8'."""
    out: list[str] = []
    ns = sorted(set(nums))
    i = 0
    while i < len(ns):
        j = i
        while j + 1 < len(ns) and ns[j + 1] == ns[j] + 1:
            j += 1
        out.append(str(ns[i]) if i == j else f"{ns[i]}-{ns[j]}")
        i = j + 1
    return ",".join(out)


def group_uncertain(flags: Iterable[str]) -> str:
    """One line for the 需確認 cell: item flags grouped by kind.

    ``["ITEM 1: PN 取自沒有標籤的第一行 = A", "ITEM 3: PN 取自沒有標籤的第一行 = B",
    "Σ ... 對不上"]`` -> ``"PN 取自沒有標籤的第一行：item 1,3；Σ ... 對不上"``.
    Per-item values stay in uncertain_fields.md / the GUI log.
    """
    groups: dict[str, list[int]] = {}
    order: list[tuple[str, str]] = []  # ("item", kind) | ("doc", text)
    for f in flags:
        m = _ITEM_FLAG.match(f)
        if m:
            kind = m.group("kind").strip()
            if kind not in groups:
                groups[kind] = []
                order.append(("item", kind))
            groups[kind].append(int(m.group("n")))
        elif ("doc", f) not in order:
            order.append(("doc", f))
    parts = [
        f"{key}：item {_ranges(groups[key])}" if typ == "item" else key
        for typ, key in order
    ]
    return "；".join(parts)


def summary_row(dec: CustomsDeclaration) -> list:
    vals = {
        "source": Path(dec.source_file).name,
        "declaration_no": dec.declaration_no,
        "bl_no": dec.bl_no,
        "shipper": dec.shipper,
        "consignee": dec.consignee,
        "packages": dec.packages,
        "package_unit": dec.package_unit,
        "gross_weight_kg": dec.gross_weight_kg,
        "line_count": len(dec.lines),
        "incoterm": dec.incoterm,
        "currency": dec.currency,
        "uncertain": group_uncertain(dec.uncertain) or None,
    }
    return [vals.get(k) for k, _ in SUMMARY_COLUMNS]


def line_rows(dec: CustomsDeclaration) -> list[list]:
    rows = []
    for ln in dec.lines:
        vals = {
            "source": Path(dec.source_file).name,
            "declaration_no": dec.declaration_no,
            "item": ln.item,
            "part_no": ln.part_no,
            "description": ln.description,
            "qty": ln.qty,
            "qty_unit": ln.qty_unit,
            "unit_price": ln.unit_price,
            "amount": ln.amount,
            "currency": ln.currency,
            "country_of_origin": ln.country_of_origin,
            "hs_code": ln.hs_code,
            # one incoterm per declaration, repeated on every line
            "incoterm": dec.incoterm or ln.incoterm,
        }
        rows.append([vals.get(k) for k, _ in LINES_COLUMNS])
    return rows


def write_customs_xlsx(decs: Iterable[CustomsDeclaration], path: Path) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    from invoice_extractor.export import _save_workbook

    wb = Workbook()
    ws = wb.active
    ws.title = SUMMARY_SHEET
    wl = wb.create_sheet(LINES_SHEET)
    ws.append([t for _k, t in SUMMARY_COLUMNS])
    wl.append([t for _k, t in LINES_COLUMNS])
    for dec in decs:
        ws.append(summary_row(dec))
        for r in line_rows(dec):
            wl.append(r)
    for sheet in (ws, wl):
        for row in sheet.iter_rows(min_row=2):
            for c in row:
                # keep text that starts with '=' as text, not a formula
                if isinstance(c.value, str) and c.value.startswith("="):
                    c.data_type = "s"
        for c in sheet[1]:
            c.font = Font(bold=True)
        sheet.freeze_panes = "A2"
    hs_col = [k for k, _ in LINES_COLUMNS].index("hs_code") + 1
    for row in wl.iter_rows(min_row=2, min_col=hs_col, max_col=hs_col):
        for c in row:
            c.number_format = "@"  # keep leading zeros of the 11-digit code
    unc_col = [k for k, _ in SUMMARY_COLUMNS].index("uncertain") + 1
    for row in ws.iter_rows(min_row=2, min_col=unc_col, max_col=unc_col):
        for c in row:
            c.alignment = Alignment(wrap_text=False, vertical="top")
    widths = {"來源檔": 18, "報單號碼": 20, "提單號碼": 18, "Shipper": 36, "CNEE": 36,
              "Des": 50, "PN": 22, "需確認": 60, "HS code": 14,
              "Uom": 8, "件數單位": 9}
    for sheet in (ws, wl):
        for c in sheet[1]:
            sheet.column_dimensions[c.column_letter].width = widths.get(c.value, 11)
    _save_workbook(wb, Path(path))
    return Path(path)
