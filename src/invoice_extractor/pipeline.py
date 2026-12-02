"""One invoice batch pipeline shared by the GUI and the CLI.

pair rows -> (customs guard) -> extract each row -> shipment-level dedupe -> write.

Both front ends call :func:`extract_rows` / :func:`write_batch` (or
:func:`run_invoice_batch`, which does both), so skips, failures, notes and the
"never overwrite Result with an empty workbook" guard cannot drift apart.
Front ends only decide how to *show* things (stderr lines vs. the GUI log).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Optional

from invoice_extractor.pairing import STATUS_PKL_ONLY, PairRow

# RowOutcome.kind values
SKIP_USER = "skipped_user"
SKIP_PKL_ONLY = "skipped_pkl_only"
SKIP_EMPTY = "skipped_empty"
OK = "ok"
FAILED = "failed"


@dataclass
class RowOutcome:
    kind: str
    row: PairRow
    label: Optional[Path] = None
    data: Optional[dict[str, Any]] = None
    hard: Optional[dict[str, Any]] = None
    error: Optional[str] = None


@dataclass
class BatchResult:
    successes: list[dict[str, Any]] = field(default_factory=list)
    failures: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    summaries: list[dict[str, Any]] = field(default_factory=list)
    outcomes: list[RowOutcome] = field(default_factory=list)
    # Shipment-level hints from dedupe_shared_packing_units (shown by both UIs)
    notes: list[str] = field(default_factory=list)
    # 報單 files removed from the rows before extraction
    customs_blocked: list[Path] = field(default_factory=list)
    # on_row display errors that were swallowed so the batch could continue
    display_errors: list[str] = field(default_factory=list)
    written: Optional[Path] = None

    def as_dict(self) -> dict[str, Any]:
        """The dict shape the GUI has always used (plus ``notes``/``customs``)."""
        d: dict[str, Any] = {
            "ok": bool(self.successes) and not self.failures,
            "written": str(self.written) if self.written else None,
            "successes": len(self.successes),
            "failures": self.failures,
            "skipped": self.skipped,
            "summaries": self.summaries,
            "notes": list(self.notes),
            "customs_blocked": [str(p) for p in self.customs_blocked],
            "display_errors": list(self.display_errors),
        }
        if not self.successes:
            d["ok"] = False
            d["error"] = "All files failed or skipped; nothing written."
        return d


def is_pkl_only(row: PairRow) -> bool:
    return row.status == STATUS_PKL_ONLY or bool(
        row.pkl_path and not row.inv_path and not row.bl_path
    )


def strip_customs_declarations(
    rows: list[PairRow],
    is_customs: Optional[Callable[[Path], bool]] = None,
) -> tuple[list[PairRow], list[Path]]:
    """Remove 報單 documents from pair rows (last-line guard before extract).

    A 報單 in any slot (INV / PKL / 提單) is taken out of that slot; a row left
    with no document is dropped. Returns ``(rows, removed_paths)``.
    """
    if is_customs is None:
        from invoice_extractor.customs.detect import is_customs_declaration_file

        is_customs = is_customs_declaration_file
    removed: list[Path] = []
    seen: set[str] = set()
    kept: list[PairRow] = []
    for row in rows:
        cleared: dict[str, None] = {}
        for attr in ("inv_path", "pkl_path", "bl_path"):
            p = getattr(row, attr)
            if p and is_customs(p):
                cleared[attr] = None
                if str(p) not in seen:
                    seen.add(str(p))
                    removed.append(Path(p))
        if cleared:
            # Work on a copy: the caller's rows (the GUI pairing list) stay as shown.
            row = replace(row, **cleared)
            if not (row.inv_path or row.pkl_path or row.bl_path):
                continue
            row.recompute_status()
        kept.append(row)
    return kept, removed


def _default_extract_row(row: PairRow, *, format_id: Optional[str] = None):
    from invoice_extractor import pairing

    return pairing.extract_pair_row(row, format_id=format_id)


def extract_rows(
    rows: list[PairRow],
    *,
    format_id: Optional[str] = None,
    extract_row: Optional[Callable[..., Optional[dict[str, Any]]]] = None,
    on_row: Optional[Callable[[RowOutcome], None]] = None,
    is_customs: Optional[Callable[[Path], bool]] = None,
) -> BatchResult:
    """Extract every pair row; never writes a file.

    ``extract_row(row, format_id=...)`` defaults to ``pairing.extract_pair_row``.
    ``on_row`` is called once per row, in order, as each finishes.
    """
    from invoice_extractor.mapping_status import mapping_status
    from invoice_extractor.pairing import dedupe_shared_packing_units

    if extract_row is None:
        extract_row = _default_extract_row
    res = BatchResult()
    rows, res.customs_blocked = strip_customs_declarations(list(rows), is_customs)

    def emit(o: RowOutcome) -> Optional[Exception]:
        """Report one outcome; a display error (e.g. console encoding) is returned."""
        res.outcomes.append(o)
        if on_row is None:
            return None
        try:
            on_row(o)
        except Exception as exc:  # never let printing abort the batch
            res.display_errors.append(f"{o.row.pair_id}: {exc}")
            return exc
        return None

    def fail(row: PairRow, label, err: str) -> None:
        res.failures.append(
            {"source_file": str(label), "error": err, "meta": {"source_file": str(label)}}
        )
        res.summaries.append(
            {
                "ok": False,
                "source": str(label),
                "error": err,
                "mapping_status": "全新／需規則",
                "pair_status": row.status,
                "format_id": None,
                "checker_verdict": None,
            }
        )
        emit(RowOutcome(FAILED, row, label=label, error=err))

    for row in rows:
        if row.skipped:
            res.skipped.append(
                {
                    "pair_id": row.pair_id,
                    "inv": row.display_inv,
                    "pkl": row.display_pkl,
                    "reason": "skipped by user",
                }
            )
            res.summaries.append(
                {
                    "ok": False,
                    "skipped": True,
                    "source": str(row.inv_path or row.pkl_path or ""),
                    "pair_status": row.status,
                    "error": "skipped",
                    "mapping_status": "—",
                    "format_id": None,
                    "checker_verdict": None,
                }
            )
            emit(RowOutcome(SKIP_USER, row))
            continue
        if is_pkl_only(row):
            res.skipped.append(
                {
                    "pair_id": row.pair_id,
                    "inv": row.display_inv,
                    "pkl": row.display_pkl,
                    "bl": row.display_bl,
                    "reason": "PKL-only (no invoice row)",
                }
            )
            res.summaries.append(
                {
                    "ok": False,
                    "skipped": True,
                    "source": str(row.pkl_path or ""),
                    "pair_status": STATUS_PKL_ONLY,
                    "error": "僅 PKL — 不寫 Summary／Lines",
                    "mapping_status": "—",
                    "format_id": None,
                    "checker_verdict": None,
                }
            )
            emit(RowOutcome(SKIP_PKL_ONLY, row))
            continue

        label = row.inv_path or row.bl_path or row.pkl_path
        try:
            data = extract_row(row, format_id=format_id)
        except Exception as exc:
            fail(row, label, str(exc))
            continue
        if data is None:
            res.skipped.append(
                {
                    "pair_id": row.pair_id,
                    "inv": row.display_inv,
                    "pkl": row.display_pkl,
                    "reason": "extract returned None",
                }
            )
            emit(RowOutcome(SKIP_EMPTY, row, label=label))
            continue
        # Everything after a successful extract (summary, the front end's OK
        # line, --record-run) is per unit: if it raises, only this unit is
        # recorded as FAIL and the batch goes on (old CLI behaviour).
        try:
            hard = data.pop("_hard")
            pair_status = data.pop("_pair_status", None) or row.status
            data.pop("_pair_id", None)
            header = data.get("header") or {}
            meta = data.get("meta") or {}
            summary = (
                {
                    "ok": True,
                    "source": str(label),
                    "invoice_no": header.get("invoice_no"),
                    "amount": header.get("amount"),
                    "item_count": len(data.get("items") or []),
                    "format_id": meta.get("format_id"),
                    "checker_verdict": hard["verdict"],
                    "mapping_status": mapping_status(meta, hard["verdict"]),
                    "pair_status": pair_status or meta.get("pair_status"),
                    "bl_no": header.get("bl_no"),
                    "bl_packages": header.get("bl_packages"),
                    "bl_gross_weight_kg": header.get("bl_gross_weight_kg"),
                    "issues": hard.get("issues") or [],
                    "text_backend": meta.get("text_backend"),
                    "text_backend_warning": meta.get("text_backend_warning"),
                }
            )
        except Exception as exc:
            fail(row, label, str(exc))
            continue
        res.successes.append(data)
        res.summaries.append(summary)
        err = emit(RowOutcome(OK, row, label=label, data=data, hard=hard))
        if err is not None:
            res.successes.pop()
            res.summaries.pop()
            res.outcomes.pop()
            fail(row, label, str(err))

    if res.successes:
        # Shipment-level: an RB shared by several invoices of one folder/BL counts once
        res.notes = list(dedupe_shared_packing_units(res.successes) or [])
    return res


def write_batch(res: BatchResult, out: Optional[Path] = None) -> Optional[Path]:
    """Write successes (and failures) to ``out`` (default Result path).

    Writes nothing when there are no successes, so an existing Result is never
    replaced by an empty one. JSON with a single success keeps the single
    extract shape. Sets and returns ``res.written``.
    """
    from invoice_extractor.export import (
        default_result_path,
        is_json_out,
        write_extract,
        write_extracts,
    )

    if not res.successes:
        res.written = None
        return None
    dest = Path(out) if out is not None else default_result_path()
    if is_json_out(dest) and len(res.successes) == 1:
        written = write_extract(res.successes[0], dest)
    else:
        written = write_extracts(res.successes, dest, failures=res.failures)
    res.written = Path(written)
    return res.written


def run_invoice_batch(
    rows: list[PairRow],
    out: Optional[Path] = None,
    **kwargs: Any,
) -> BatchResult:
    """:func:`extract_rows` then :func:`write_batch`."""
    res = extract_rows(rows, **kwargs)
    write_batch(res, out)
    return res
