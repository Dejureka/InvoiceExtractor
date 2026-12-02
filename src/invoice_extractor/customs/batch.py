"""報單 batch: files -> parsed declarations -> CustomsExtract_Result.xlsx.

Shared by the CLI (``--doc-type customs``) and the GUI 報單 view.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from invoice_extractor.customs.extract import CustomsDeclaration

NOT_CUSTOMS_MESSAGE = "不是報單（認不出報單格式）"
NO_LINES_MESSAGE = "一個品項都沒讀到（不寫進結果；請核對報單）"
NO_TEXT_LAYER_MESSAGE = "沒有文字層（可能是掃描檔），無法判斷是不是報單；報單請用電子 PDF"


@dataclass
class CustomsBatch:
    declarations: list[CustomsDeclaration] = field(default_factory=list)
    not_customs: list[Path] = field(default_factory=list)
    # subset of not_customs: PDFs without any text layer (e.g. scans)
    no_text_layer: list[Path] = field(default_factory=list)
    failures: list[tuple[Path, str]] = field(default_factory=list)
    # on_file errors (e.g. console encoding); that file is FAIL, the batch goes on
    display_errors: list[str] = field(default_factory=list)
    written: Optional[Path] = None


def run_customs_batch(
    paths: list[Path],
    out: Optional[Path] = None,
    *,
    on_file: Optional[Callable[[str, Path, object], None]] = None,
) -> CustomsBatch:
    """Parse every 報單 in ``paths``; write ``out`` (default CustomsExtract_Result.xlsx).

    Non-報單 files are reported, never parsed. Nothing is written when no
    declaration was parsed. ``on_file(kind, path, detail)`` gets
    ``("ok", path, declaration)``, ``("skip", path, message)`` or
    ``("fail", path, error)``.
    """
    from invoice_extractor.customs import detect
    from invoice_extractor.customs import extract as cx
    from invoice_extractor.customs.export import write_customs_xlsx
    from invoice_extractor.customs.schema import default_customs_result_path

    res = CustomsBatch()

    def emit(kind: str, path: Path, detail: object) -> Optional[Exception]:
        if on_file is None:
            return None
        try:
            on_file(kind, path, detail)
        except Exception as exc:  # never let printing abort the batch
            res.display_errors.append(f"{path.name}: {exc}")
            return exc
        return None

    def fail(path: Path, err: str) -> None:
        res.failures.append((path, err))
        emit("fail", path, err)

    for p in paths:
        p = Path(p)
        if not detect.is_customs_declaration_file(p):
            res.not_customs.append(p)
            if p.suffix.lower() == ".pdf" and p.is_file() and not detect.has_text_layer(p):
                res.no_text_layer.append(p)
                emit("skip", p, NO_TEXT_LAYER_MESSAGE)
            else:
                emit("skip", p, NOT_CUSTOMS_MESSAGE)
            continue
        try:
            dec = cx.extract_customs(p)
        except Exception as exc:
            fail(p, str(exc))
            continue
        if not dec.lines:
            fail(p, NO_LINES_MESSAGE)
            continue
        err = emit("ok", p, dec)
        if err is not None:
            fail(p, f"輸出訊息失敗：{err}")
            continue
        res.declarations.append(dec)
    if not res.declarations:
        return res
    dest = Path(out) if out is not None else default_customs_result_path()
    if dest.suffix.lower() == ".json":
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(
            json.dumps([d.to_dict() for d in res.declarations], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    else:
        write_customs_xlsx(res.declarations, dest)
    res.written = dest
    return res
