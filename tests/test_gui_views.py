"""Pure view-switch rules behind the GUI selector (no tkinter needed)."""

from invoice_extractor import gui_views as v


def test_invoice_is_default_and_first():
    assert v.DEFAULT_VIEW == v.VIEW_INVOICE
    assert v.view_keys() == [v.VIEW_INVOICE, v.VIEW_CUSTOMS]


def test_unknown_view_falls_back_to_invoice():
    assert v.normalize_view(None) == v.VIEW_INVOICE
    assert v.normalize_view("nope") == v.VIEW_INVOICE
    assert v.normalize_view(v.VIEW_CUSTOMS) == v.VIEW_CUSTOMS


def test_drop_goes_to_the_view_on_screen():
    assert v.drop_target(v.VIEW_INVOICE) == v.VIEW_INVOICE
    assert v.drop_target(v.VIEW_CUSTOMS) == v.VIEW_CUSTOMS
    assert v.drop_target(None) == v.VIEW_INVOICE


def test_status_text_per_view():
    assert v.status_for_view(v.VIEW_INVOICE, "Ready") == "Ready"
    assert "報單" in v.status_for_view(v.VIEW_CUSTOMS, "Ready")
    assert "CustomsExtract_Result.xlsx" in v.CUSTOMS_HINT


def test_customs_summary_lines_lists_uncertain_and_skips():
    from pathlib import Path

    from invoice_extractor.customs.extract import CustomsDeclaration

    d = CustomsDeclaration(source_file="/x/decl.pdf", declaration_no="ZZ/ /15/999/00001",
                           uncertain=["ITEM 1: PN 找不到"])
    lines = v.customs_summary_lines([d], [Path("inv.pdf")], [(Path("bad.pdf"), "boom")], Path("C.xlsx"))
    assert lines[0] == "Wrote: C.xlsx"
    assert any("需確認: ITEM 1" in s for s in lines)
    assert "SKIP inv.pdf: 不是報單" in lines and "FAIL bad.pdf: boom" in lines
    assert v.customs_summary_lines([], [], [], None)[0].startswith("沒有寫檔")


def test_gui_without_paths_helper():
    from pathlib import Path

    from invoice_extractor.gui import _without_paths

    a, b, c = Path("a.pdf"), Path("b.pdf"), Path("c.pdf")
    assert _without_paths([a, b, c], [b]) == [a, c]
