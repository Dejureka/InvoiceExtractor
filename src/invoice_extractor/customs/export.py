"""Write CustomsExtract_Result.xlsx (Summary + Lines). Never touches the invoice Result."""

from __future__ import annotations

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


def summary_row(dec: CustomsDeclaration) -> list:
    vals = {
        "source": Path(dec.source_file).name,
        "declaration_no": dec.declaration_no,
        "bl_no": dec.bl_no,
        "shipper": dec.shipper,
        "consignee": dec.consignee,
        "packages": dec.packages,
        "gross_weight_kg": dec.gross_weight_kg,
        "line_count": len(dec.lines),
        "incoterm": dec.incoterm,
        "currency": dec.currency,
        "uncertain": "\n".join(dec.uncertain) or None,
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
            c.alignment = Alignment(wrap_text=True, vertical="top")
    widths = {"來源檔": 18, "報單號碼": 20, "提單號碼": 18, "Shipper": 36, "CNEE": 36,
              "Des": 50, "PN": 22, "需確認": 60, "HS code": 14}
    for sheet in (ws, wl):
        for c in sheet[1]:
            sheet.column_dimensions[c.column_letter].width = widths.get(c.value, 11)
    _save_workbook(wb, Path(path))
    return Path(path)
