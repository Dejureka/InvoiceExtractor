"""Recognise a Taiwan customs declaration (報單) from its text layer.

報單 PDFs always carry a text layer, so detection reads the layer only (never
OCR). One keyword is never enough: workflow notes, forwarder notices and
invoices may quote 「報單號碼」, 主／分提單號碼 or 營業稅. A file counts as a 報單
only with at least two *strong* signals (declaration title / 報單類別 such as
"G1外貨進口", numbered form boxes such as "主提單號碼(8)", a CCC code with check
digit such as "7407.10.30.00-7") and three signals in total (adding form-field
labels, ROC dates such as "115/11/05", duty/tax lines).
"""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Iterable

CUSTOMS_SKIP_MESSAGE = "看起來是報單（海關進口／出口報單），不當發票抽；請改用「報單」畫面"

# --- Strong signals (only a declaration has these) -------------------------
# A. Declaration title / 報單類別 wording. A bare 「報單號碼」 is NOT here: forwarder
#    notices and workflow notes quote it as a reference field.
TITLE_MARKERS: tuple[str, ...] = (
    "進口報單",
    "出口報單",
    "貨物報單",
    "報單副本",
    "報單類別",
)
# 報單類別 code + name as printed on the form, e.g. "G1外貨進口".
_DECL_TYPE = re.compile(r"[A-Z][0-9](外貨|國貨|保稅|本地)\S{0,6}?(進口|出口)")
# B. Numbered form boxes: a CJK label followed by its box number, e.g.
#    "主提單號碼(8)", "離岸價格(17)". Counted when >= MIN_NUMBERED_BOXES.
_NUMBERED_BOX = re.compile(r"[\u4e00-\u9fff]{2,10}[(（][0-9]{1,2}[)）]")
MIN_NUMBERED_BOXES = 2
# C. Taiwan CCC code with check digit, e.g. "7407.10.30.00-7".
_CCC_CODE = re.compile(r"(?<![0-9.])[0-9]{4}\.[0-9]{2}\.[0-9]{2}\.[0-9]{2}-[0-9](?![0-9])")

# --- Supporting signals -----------------------------------------------------
# D. Form-field labels typical of the 關務署 declaration (>= MIN_FIELD_MARKERS).
FIELD_MARKERS: tuple[str, ...] = (
    "關務署",
    "納稅義務人",
    "報關人",
    "專責人員",
    "收單關別",
    "通關方式",
    "稅則號別",
    "完稅價格",
    "生產國別",
    "起運口岸",
    "繳稅方式",
    "貨物存放處所",
    "海關監管編號",
    "離岸價格",
    "主提單號碼",
    "分提單號碼",
    "統計方式",
    "報單號碼",
)
MIN_FIELD_MARKERS = 3
# E. ROC (民國) calendar date as the form prints it, e.g. "115/11/05".
_ROC_DATE = re.compile(r"(?<![0-9/])1[0-9]{2}/[01][0-9]/[0-3][0-9](?![0-9/])")
# F. Duty / tax lines.
TAX_MARKERS: tuple[str, ...] = ("營業稅", "推廣貿易服務費", "進口稅", "貨物稅")

# A file is a 報單 when it shows >= MIN_STRONG strong signals (A/B/C) and
# >= MIN_SIGNALS signals in total.
MIN_STRONG = 2
MIN_SIGNALS = 3

_SPACE = re.compile(r"[\s\u3000]+")


def _normalise(text: str) -> str:
    # Layout text often spaces CJK glyphs out ("報 單 號 碼"); drop all spacing.
    return _SPACE.sub("", text or "")


def customs_signals(text: str) -> dict[str, list[str]]:
    """Every 報單 signal found in ``text``, grouped by signal name.

    Keys: ``title``, ``numbered_boxes``, ``ccc_code`` (strong) and
    ``fields``, ``roc_date``, ``tax`` (supporting). Values are the matches.
    """
    flat = _normalise(text)
    raw = text or ""
    title = [m for m in TITLE_MARKERS if m in flat]
    title += [m.group(0) for m in _DECL_TYPE.finditer(flat)]
    return {
        "title": title,
        "numbered_boxes": sorted({m.group(0) for m in _NUMBERED_BOX.finditer(flat)}),
        "ccc_code": sorted({m.group(0) for m in _CCC_CODE.finditer(raw)}),
        "fields": [m for m in FIELD_MARKERS if m in flat],
        "roc_date": sorted({m.group(0) for m in _ROC_DATE.finditer(raw)}),
        "tax": [m for m in TAX_MARKERS if m in flat],
    }


def _signal_hits(sig: dict[str, list[str]]) -> tuple[int, int]:
    strong = (
        bool(sig["title"])
        + (len(sig["numbered_boxes"]) >= MIN_NUMBERED_BOXES)
        + bool(sig["ccc_code"])
    )
    support = (
        (len(sig["fields"]) >= MIN_FIELD_MARKERS)
        + bool(sig["roc_date"])
        + bool(sig["tax"])
    )
    return strong, strong + support


def customs_markers(text: str) -> tuple[list[str], list[str]]:
    """``(title_markers_found, field_markers_found)`` (compat helper)."""
    sig = customs_signals(text)
    return sig["title"], sig["fields"]


def looks_like_customs_declaration(text: str) -> bool:
    """True when ``text`` reads like a Taiwan 報單 (see module docstring)."""
    strong, total = _signal_hits(customs_signals(text))
    return strong >= MIN_STRONG and total >= MIN_SIGNALS


@lru_cache(maxsize=1024)
def _cached_file_check(key: str, _mtime_ns: int, _size: int) -> bool:
    from invoice_extractor.text_layer import extract_layout_text

    try:
        text, _backend, _needs_ocr = extract_layout_text(Path(key))
    except Exception:
        return False
    return looks_like_customs_declaration(text)


def is_customs_declaration_file(path: str | Path) -> bool:
    """True for a PDF whose text layer is a 報單. Never raises, never OCRs.

    Non-PDF inputs (Excel, images) are never treated as 報單.
    """
    p = Path(path)
    if p.suffix.lower() != ".pdf":
        return False
    try:
        st = os.stat(p)
        key = str(p.resolve())
    except OSError:
        return False
    return _cached_file_check(key, st.st_mtime_ns, st.st_size)


def split_customs_declarations(
    paths: Iterable[Path],
) -> tuple[list[Path], list[Path]]:
    """Split inputs into ``(kept, customs)`` preserving order."""
    kept: list[Path] = []
    customs: list[Path] = []
    for p in paths:
        (customs if is_customs_declaration_file(p) else kept).append(Path(p))
    return kept, customs
