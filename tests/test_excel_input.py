"""Excel input acceptance, cell→text, and skip rules."""

from __future__ import annotations

from pathlib import Path

import pytest
from openpyxl import Workbook

from invoice_extractor.cli import collect_pdfs
from invoice_extractor.excel_text import (
    NOTE_ALL_SHEETS_HIDDEN,
    ExcelUnsupportedError,
    backend_reports_all_sheets_hidden,
    should_skip_input,
    workbook_to_text,
)
from invoice_extractor.pairing import auto_pair, excel_looks_empty
from invoice_extractor.mapping_status import LABEL_NEW_NEEDS_RULES, mapping_status
from invoice_extractor.rules_engine import extract_invoice


def _write_sample_xlsx(path: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "INV"
    ws.append(["Invoice No", "Amount", "Currency"])
    ws.append(["XLSX-DEMO-001", 1234.5, "USD"])
    ws2 = wb.create_sheet("Lines")
    ws2.append(["PN", "Qty"])
    ws2.append(["ABC-1", 2])
    wb.save(path)
    wb.close()
    return path


def test_workbook_to_text_sheets_and_tabs(tmp_path: Path):
    xlsx = _write_sample_xlsx(tmp_path / "sample_inv.xlsx")
    text, backend = workbook_to_text(xlsx)
    assert backend == "excel/openpyxl"
    assert "=== Sheet: INV ===" in text
    assert "=== Sheet: Lines ===" in text
    assert "Invoice No\tAmount\tCurrency" in text
    assert "XLSX-DEMO-001\t1234.5\tUSD" in text
    assert "ABC-1\t2" in text


def test_xls_raises_clear_message_on_corrupt(tmp_path: Path):
    fake = tmp_path / "legacy.xls"
    fake.write_bytes(b"not-a-real-xls")
    with pytest.raises(ExcelUnsupportedError, match="Cannot open Excel file"):
        workbook_to_text(fake)


def test_collect_accepts_xlsx_and_skips_result(tmp_path: Path):
    good = _write_sample_xlsx(tmp_path / "vendor_inv.xlsx")
    result = tmp_path / "InvoiceExtract_Result.xlsx"
    _write_sample_xlsx(result)
    template = tmp_path / "InvoiceExtract_Template.xlsx"
    _write_sample_xlsx(template)
    ocr_dir = tmp_path / "ocr_out"
    ocr_dir.mkdir()
    ocr_xlsx = ocr_dir / "scan.xlsx"
    _write_sample_xlsx(ocr_xlsx)
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4")

    files, errors = collect_pdfs([tmp_path])
    names = {f.name for f in files}
    assert "vendor_inv.xlsx" in names
    assert "a.pdf" in names
    assert "InvoiceExtract_Result.xlsx" not in names
    assert "InvoiceExtract_Template.xlsx" not in names
    assert "scan.xlsx" not in names  # under ocr_out/
    assert should_skip_input(result)
    assert should_skip_input(ocr_xlsx)


def test_collect_single_xlsx(tmp_path: Path):
    xlsx = _write_sample_xlsx(tmp_path / "one.xlsx")
    files, errors = collect_pdfs([xlsx])
    assert errors == []
    assert files == [xlsx]


def test_unmatched_excel_needs_rules(tmp_path: Path):
    xlsx = _write_sample_xlsx(tmp_path / "unknown_vendor.xlsx")
    result = extract_invoice(xlsx)
    data = result.to_dict()
    meta = data["meta"]
    assert meta.get("source_kind") == "excel"
    assert meta.get("text_backend") == "excel/openpyxl"
    assert meta.get("format_id") in (None, "")
    assert meta.get("needs_gold") is True
    assert mapping_status(meta, None) == LABEL_NEW_NEEDS_RULES


def test_xls_extract_notes_on_corrupt(tmp_path: Path):
    fake = tmp_path / "legacy.xls"
    fake.write_bytes(b"not-a-real-xls")
    result = extract_invoice(fake)
    meta = result.to_dict()["meta"]
    assert meta.get("source_kind") == "excel"
    assert meta.get("needs_gold") is True
    assert "cannot open" in (meta.get("notes") or "").lower() or "xls" in (meta.get("notes") or "").lower()


def _write_sample_xls(path: Path) -> Path:
    """Minimal BIFF8 .xls via xlrd-writable path: use LibreOffice? Prefer xlwt if present, else skip.
    Create with xlrd's companion — use openpyxl is xlsx only. Use a real fixture if available.
    """
    import xlrd
    # Build a tiny BIFF workbook with the `xlwt` package if available; else craft via soffice.
    try:
        import xlwt
    except ImportError:
        pytest.importorskip("xlwt")
        import xlwt
    wb = xlwt.Workbook()
    ws = wb.add_sheet("INV")
    ws.write(0, 0, "Invoice No")
    ws.write(0, 1, "Amount")
    ws.write(0, 2, "Currency")
    ws.write(1, 0, "XLS-DEMO-001")
    ws.write(1, 1, 99.5)
    ws.write(1, 2, "USD")
    wb.save(str(path))
    return path


def test_workbook_to_text_xls(tmp_path: Path):
    pytest.importorskip("xlrd")
    try:
        import xlwt  # noqa: F401
    except ImportError:
        pytest.skip("xlwt needed to synthesize .xls fixture")
    xls = _write_sample_xls(tmp_path / "sample_inv.xls")
    text, backend = workbook_to_text(xls)
    assert backend == "excel/xlrd"
    assert "=== Sheet: INV ===" in text
    assert "Invoice No\tAmount\tCurrency" in text
    assert "XLS-DEMO-001" in text


VISIBLE_TOKEN = "VISIBLE_SHEET_TOKEN_AAAA"
HIDDEN_TOKEN = "HIDDEN_SHEET_TOKEN_BBBB"
VERY_HIDDEN_TOKEN = "VERY_HIDDEN_SHEET_TOKEN_CCCC"


def _write_visibility_xlsx(path: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "VisibleInv"
    ws.append(["Invoice No", "Amount"])
    ws.append(["VIS-001", VISIBLE_TOKEN])
    hidden = wb.create_sheet("HiddenCalc")
    hidden.append(["Secret"])
    hidden.append([HIDDEN_TOKEN])
    hidden.sheet_state = "hidden"
    very = wb.create_sheet("VeryHiddenCalc")
    very.append(["Secret"])
    very.append([VERY_HIDDEN_TOKEN])
    very.sheet_state = "veryHidden"
    wb.save(path)
    wb.close()
    return path


def _write_visibility_xls(path: Path) -> Path:
    xlwt = pytest.importorskip("xlwt")
    wb = xlwt.Workbook()
    visible = wb.add_sheet("VisibleInv")
    visible.write(0, 0, "Invoice No")
    visible.write(0, 1, "Amount")
    visible.write(1, 0, "VIS-001")
    visible.write(1, 1, VISIBLE_TOKEN)
    hidden = wb.add_sheet("HiddenCalc")
    hidden.write(0, 0, "Secret")
    hidden.write(1, 0, HIDDEN_TOKEN)
    hidden.visibility = 1
    very = wb.add_sheet("VeryHiddenCalc")
    very.write(0, 0, "Secret")
    very.write(1, 0, VERY_HIDDEN_TOKEN)
    very.visibility = 2
    wb.save(str(path))
    return path


def test_workbook_to_text_skips_hidden_and_veryhidden_xlsx(tmp_path: Path):
    xlsx = _write_visibility_xlsx(tmp_path / "mixed_vis.xlsx")
    text, backend = workbook_to_text(xlsx)
    assert backend == "excel/openpyxl"
    assert "=== Sheet: VisibleInv ===" in text
    assert "VIS-001" in text
    assert VISIBLE_TOKEN in text
    assert "=== Sheet: HiddenCalc ===" not in text
    assert "=== Sheet: VeryHiddenCalc ===" not in text
    assert HIDDEN_TOKEN not in text
    assert VERY_HIDDEN_TOKEN not in text


def test_workbook_to_text_skips_hidden_and_veryhidden_xls(tmp_path: Path):
    pytest.importorskip("xlrd")
    xls = _write_visibility_xls(tmp_path / "mixed_vis.xls")
    text, backend = workbook_to_text(xls)
    assert backend == "excel/xlrd"
    assert "=== Sheet: VisibleInv ===" in text
    assert "VIS-001" in text
    assert VISIBLE_TOKEN in text
    assert "=== Sheet: HiddenCalc ===" not in text
    assert "=== Sheet: VeryHiddenCalc ===" not in text
    assert HIDDEN_TOKEN not in text
    assert VERY_HIDDEN_TOKEN not in text


def _set_xlsx_sheet_states(path: Path, states: list[str]) -> Path:
    """Rewrite workbook.xml ``state`` so tests can build all-hidden workbooks."""
    import re
    import zipfile
    from io import BytesIO

    xml_name = "xl/workbook.xml"
    with zipfile.ZipFile(path, "r") as zin:
        parts = {name: zin.read(name) for name in zin.namelist()}
    xml = parts[xml_name].decode("utf-8")
    tags = re.findall(r"<sheet\b[^>]*?/?>", xml)
    if len(tags) != len(states):
        raise AssertionError(f"expected {len(states)} sheets, found {len(tags)}")

    def _patch(tag: str, state: str) -> str:
        if re.search(r'\sstate="[^"]*"', tag):
            return re.sub(r'\sstate="[^"]*"', f' state="{state}"', tag, count=1)
        return re.sub(r"\s*/>$", f' state="{state}"/>', tag)

    for tag, state in zip(tags, states, strict=True):
        xml = xml.replace(tag, _patch(tag, state), 1)
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as zout:
        for name, data in parts.items():
            zout.writestr(name, xml.encode("utf-8") if name == xml_name else data)
    path.write_bytes(buf.getvalue())
    return path


def _write_all_hidden_xlsx(path: Path) -> Path:
    """Three sheets: hidden, hidden, veryHidden (openpyxl cannot save this itself)."""
    wb = Workbook()
    first = wb.active
    first.title = "HiddenOne"
    first.append(["Secret", HIDDEN_TOKEN])
    first.append([111, 222])
    second = wb.create_sheet("HiddenTwo")
    second.append(["Secret", "HIDDEN_SHEET_TOKEN_TWO"])
    second.append([333])
    third = wb.create_sheet("VeryHiddenThree")
    third.append(["Secret", VERY_HIDDEN_TOKEN])
    third.append([444])
    wb.save(path)
    wb.close()
    return _set_xlsx_sheet_states(path, ["hidden", "hidden", "veryHidden"])


def _write_all_hidden_xls(path: Path) -> Path:
    xlwt = pytest.importorskip("xlwt")
    wb = xlwt.Workbook()
    hidden = wb.add_sheet("HiddenOne")
    hidden.write(0, 0, "Secret")
    hidden.write(0, 1, HIDDEN_TOKEN)
    hidden.write(1, 0, 111)
    hidden.visibility = 1
    very = wb.add_sheet("VeryHiddenTwo")
    very.write(0, 0, "Secret")
    very.write(0, 1, VERY_HIDDEN_TOKEN)
    very.write(1, 0, 222)
    very.visibility = 2
    wb.save(str(path))
    return path


def _assert_all_hidden_needs_gold(path: Path, backend_prefix: str) -> None:
    text, backend = workbook_to_text(path)
    assert text == ""
    assert backend.startswith(backend_prefix)
    assert backend_reports_all_sheets_hidden(backend)
    assert HIDDEN_TOKEN not in text
    assert VERY_HIDDEN_TOKEN not in text
    assert not excel_looks_empty(path)
    rows = auto_pair([path])
    assert rows, "expected one pairing row, not a skip"
    assert not any(row.skipped for row in rows)
    result = extract_invoice(path)
    meta = result.to_dict()["meta"]
    assert meta.get("needs_gold") is True
    assert meta.get("notes") == NOTE_ALL_SHEETS_HIDDEN
    assert backend_reports_all_sheets_hidden(meta.get("text_backend"))


def test_all_hidden_xlsx_needs_gold_not_skipped(tmp_path: Path):
    xlsx = _write_all_hidden_xlsx(tmp_path / "all_hidden.xlsx")
    _assert_all_hidden_needs_gold(xlsx, "excel/openpyxl")


def test_all_hidden_xls_needs_gold_not_skipped(tmp_path: Path):
    pytest.importorskip("xlrd")
    xls = _write_all_hidden_xls(tmp_path / "all_hidden.xls")
    _assert_all_hidden_needs_gold(xls, "excel/xlrd")


def _write_row_col_xlsx(path: Path, *, hide_row_and_col: bool) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "INV"
    ws["A1"] = "KEEP"
    ws["B1"] = "COL_TOKEN"
    ws["A2"] = "ROW_TOKEN"
    ws["B2"] = 12
    if hide_row_and_col:
        ws.row_dimensions[2].hidden = True
        ws.column_dimensions["B"].hidden = True
    wb.save(path)
    wb.close()
    return path


def test_hidden_rows_and_columns_leave_text_unchanged(tmp_path: Path):
    plain = _write_row_col_xlsx(tmp_path / "plain.xlsx", hide_row_and_col=False)
    hidden = _write_row_col_xlsx(tmp_path / "rowcol_hidden.xlsx", hide_row_and_col=True)
    text_plain, backend_plain = workbook_to_text(plain)
    text_hidden, backend_hidden = workbook_to_text(hidden)
    assert backend_plain == backend_hidden == "excel/openpyxl"
    assert text_plain == text_hidden
    assert "KEEP" in text_hidden
    assert "COL_TOKEN" in text_hidden
    assert "ROW_TOKEN" in text_hidden
