"""Output columns for CustomsExtract_Result.xlsx.

Kept separate from the invoice ``schema.Header`` / ``Item`` on purpose: the
invoice checker and Summary/Lines writer must never see 報單 rows.
"""

from __future__ import annotations

from pathlib import Path

CUSTOMS_RESULT_NAME = "CustomsExtract_Result.xlsx"

# (field key, column title) — header block, one row per declaration.
HEADER_FIELDS: tuple[tuple[str, str], ...] = (
    ("declaration_no", "報單號碼"),
    ("bl_no", "提單號碼"),
    ("shipper", "Shipper"),
    ("consignee", "CNEE"),
    ("packages", "件數"),
    ("package_unit", "件數單位"),
    ("gross_weight_kg", "毛重"),
)

# (field key, column title) — one row per declaration line item.
LINE_FIELDS: tuple[tuple[str, str], ...] = (
    ("item", "ITEM"),
    ("part_no", "PN"),
    ("description", "Des"),
    ("qty", "Qty"),
    ("qty_unit", "Uom"),
    ("unit_price", "Unt"),
    ("amount", "Amt"),
    ("currency", "Currency"),
    ("country_of_origin", "Coo"),
    ("hs_code", "HS code"),
    ("incoterm", "incoterm"),
)


def default_customs_result_path(root: Path | None = None) -> Path:
    """``CustomsExtract_Result.xlsx`` beside ``InvoiceExtract_Result.xlsx``."""
    from invoice_extractor.export import tool_root

    base = root if root is not None else tool_root()
    return Path(base) / CUSTOMS_RESULT_NAME
