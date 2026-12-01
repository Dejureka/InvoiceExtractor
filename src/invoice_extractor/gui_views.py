"""Pure view-switch rules for the GUI (testable without tkinter).

The main window holds a small selector bar and a container; each view is a
Frame stacked in the same grid cell and brought forward with ``tkraise``.
"""

from __future__ import annotations

VIEW_INVOICE = "invoice"
VIEW_CUSTOMS = "customs"

# (key, selector label) in display order
VIEWS: tuple[tuple[str, str], ...] = (
    (VIEW_INVOICE, "發票 Invoice"),
    (VIEW_CUSTOMS, "報單 Customs"),
)
DEFAULT_VIEW = VIEW_INVOICE

CUSTOMS_TITLE = "報單 Files（電子 PDF；可多選／資料夾）"
CUSTOMS_HINT = (
    "報單另外輸出 CustomsExtract_Result.xlsx（不動 InvoiceExtract_Result.xlsx）。"
    "不是報單的檔會略過。"
)


def view_keys() -> list[str]:
    return [k for k, _ in VIEWS]


def normalize_view(view: str | None) -> str:
    """Unknown / empty view keys fall back to the invoice view."""
    return view if view in view_keys() else DEFAULT_VIEW


def drop_target(view: str | None) -> str:
    """Which view receives a file drop: always the one on screen."""
    return normalize_view(view)


def status_for_view(view: str | None, invoice_status: str) -> str:
    """Status-bar text after switching views."""
    if normalize_view(view) == VIEW_CUSTOMS:
        return "報單 Customs — 拖入或選擇報單 PDF，按 Extract 報單"
    return invoice_status


def customs_summary_lines(declarations, not_customs, failures, written, no_text_layer=()) -> list[str]:
    """Log lines after a 報單 batch (GUI)."""
    from pathlib import Path

    lines = [f"Wrote: {written}" if written else "沒有寫檔（沒有可抽的報單）"]
    for d in declarations:
        lines.append(
            f"OK {Path(d.source_file).name}: 報單 {d.declaration_no} 提單 {d.bl_no} "
            f"件數 {d.packages} {d.package_unit or ''} 毛重 {d.gross_weight_kg} 項數 {len(d.lines)}"
        )
        for u in d.uncertain:
            lines.append(f"    需確認: {u}")
    scans = {str(p) for p in no_text_layer}
    for p in not_customs:
        why = "沒有文字層（掃描檔？報單請用電子 PDF）" if str(p) in scans else "不是報單"
        lines.append(f"SKIP {Path(p).name}: {why}")
    for p, err in failures:
        lines.append(f"FAIL {Path(p).name}: {err}")
    return lines
