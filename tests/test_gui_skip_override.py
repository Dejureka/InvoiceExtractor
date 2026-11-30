"""Re-applying a user "skip" after re-pairing must only skip that same unit (no tkinter)."""

from __future__ import annotations

from pathlib import Path

from invoice_extractor.gui import _apply_skip_override
from invoice_extractor.pairing import (
    STATUS_BL_ONLY,
    STATUS_INV_ONLY,
    STATUS_INV_PKL,
    STATUS_PKL_ONLY,
    PairRow,
)


def _row(pid, inv=None, pkl=None, bl=None, status=STATUS_INV_ONLY, skipped=False):
    return PairRow(
        pair_id=pid,
        inv_path=Path(inv) if inv else None,
        pkl_path=Path(pkl) if pkl else None,
        bl_path=Path(bl) if bl else None,
        status=status,
        skipped=skipped,
    )


def _skipped(rows):
    return [r.pair_id for r in rows if r.skipped]


def test_skipping_one_inv_only_row_does_not_skip_other_inv_only_rows():
    old = _row("P1", inv="/b/a_inv.pdf", skipped=True)
    rows = [_row("P1", inv="/b/a_inv.pdf"), _row("P2", inv="/b/b_inv.pdf"), _row("P3", inv="/b/c_inv.pdf")]
    _apply_skip_override(rows, old)
    assert _skipped(rows) == ["P1"]


def test_skipping_inv_pkl_pair_still_skips_that_invoice_after_repair():
    old = _row("P1", inv="/b/a_inv.pdf", pkl="/b/a_pl.pdf", status=STATUS_INV_PKL, skipped=True)
    rows = [
        _row("P1", inv="/b/a_inv.pdf", pkl="/b/a_pl.pdf", status=STATUS_INV_PKL),
        _row("P2", inv="/b/b_inv.pdf"),
    ]
    _apply_skip_override(rows, old)
    assert _skipped(rows) == ["P1"]


def test_skipping_one_invoice_of_a_shared_pkl_does_not_skip_its_siblings():
    shared = "/b/shared_pl.pdf"
    old = _row("P1", inv="/b/a_inv.pdf", pkl=shared, status=STATUS_INV_PKL, skipped=True)
    rows = [
        _row("P1", inv="/b/a_inv.pdf", pkl=shared, status=STATUS_INV_PKL),
        _row("P2", inv="/b/b_inv.pdf", pkl=shared, status=STATUS_INV_PKL),
    ]
    _apply_skip_override(rows, old)
    assert _skipped(rows) == ["P1"]


def test_skipping_a_pkl_only_row_does_not_skip_invoice_rows():
    old = _row("P3", pkl="/b/x_pl.pdf", status=STATUS_PKL_ONLY, skipped=True)
    rows = [_row("P1", inv="/b/a_inv.pdf"), _row("P3", pkl="/b/x_pl.pdf", status=STATUS_PKL_ONLY)]
    _apply_skip_override(rows, old)
    assert _skipped(rows) == ["P3"]


def test_skipping_a_bl_only_row_skips_only_that_bl():
    old = _row("P4", bl="/b/bl1.pdf", status=STATUS_BL_ONLY, skipped=True)
    rows = [
        _row("P1", inv="/b/a_inv.pdf"),
        _row("P2", inv="/b/b_inv.pdf", pkl="/b/b_pl.pdf", status=STATUS_INV_PKL),
        _row("P4", bl="/b/bl1.pdf", status=STATUS_BL_ONLY),
        _row("P5", bl="/b/bl2.pdf", status=STATUS_BL_ONLY),
    ]
    _apply_skip_override(rows, old)
    assert _skipped(rows) == ["P4"]


def test_skipped_invoice_that_moved_to_a_new_pair_stays_skipped():
    """After adding its PKL, the same invoice (now INV+PKL) is still skipped."""
    old = _row("P1", inv="/b/a_inv.pdf", skipped=True)
    rows = [_row("P7", inv="/b/a_inv.pdf", pkl="/b/a_pl.pdf", status=STATUS_INV_PKL), _row("P8", inv="/b/b_inv.pdf")]
    _apply_skip_override(rows, old)
    assert _skipped(rows) == ["P7"]
