"""Shared GUI/CLI invoice batch pipeline (invoice_extractor.pipeline)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from invoice_extractor import pipeline
from invoice_extractor.customs import detect
from invoice_extractor.pairing import (
    STATUS_BL_ONLY,
    STATUS_INV_ONLY,
    STATUS_INV_PKL,
    STATUS_PKL_ONLY,
    PairRow,
)


def _data(row, format_id=None):
    p = row.inv_path or row.bl_path
    return {
        "header": {"invoice_no": p.stem, "amount": 1.0, "currency": "USD"},
        "items": [{"part_no": "P", "qty": 1}],
        "meta": {"format_id": format_id or "demo", "confidence": "rules",
                 "source_file": str(p), "pair_status": row.status},
        "_hard": {"verdict": "pass", "issues": []},
        "_pair_status": row.status,
    }


def _touch(tmp_path, name):
    p = tmp_path / name
    p.write_bytes(b"%PDF-1.4 fake")
    return p


@pytest.fixture(autouse=True)
def no_customs(monkeypatch):
    monkeypatch.setattr(detect, "is_customs_declaration_file", lambda p: False)


def test_outcome_kinds_in_row_order(tmp_path):
    a, b, c, d = (_touch(tmp_path, n) for n in ("a.pdf", "b.pdf", "c.pdf", "d.pdf"))
    rows = [
        PairRow("P1", inv_path=a, status=STATUS_INV_ONLY),
        PairRow("P2", pkl_path=b, status=STATUS_PKL_ONLY),
        PairRow("P3", inv_path=c, status=STATUS_INV_ONLY, skipped=True),
        PairRow("P4", inv_path=d, status=STATUS_INV_ONLY),
    ]

    def ext(row, format_id=None):
        if row.inv_path == d:
            raise RuntimeError("boom")
        return _data(row, format_id)

    seen = []
    res = pipeline.extract_rows(rows, format_id="fmt", extract_row=ext, on_row=seen.append)
    assert [o.kind for o in seen] == [pipeline.OK, pipeline.SKIP_PKL_ONLY, pipeline.SKIP_USER, pipeline.FAILED]
    assert res.successes[0]["meta"]["format_id"] == "fmt"
    assert "_hard" not in res.successes[0] and "_pair_status" not in res.successes[0]
    assert len(res.failures) == 1 and res.failures[0]["error"] == "boom"
    assert [s["reason"] for s in res.skipped] == ["PKL-only (no invoice row)", "skipped by user"]
    assert res.written is None  # extract_rows never writes


def test_empty_extract_is_skipped(tmp_path):
    a = _touch(tmp_path, "a.pdf")
    res = pipeline.extract_rows([PairRow("P1", inv_path=a, status=STATUS_INV_ONLY)],
                                extract_row=lambda r, format_id=None: None)
    assert [o.kind for o in res.outcomes] == [pipeline.SKIP_EMPTY]
    assert res.skipped[0]["reason"] == "extract returned None"


def test_write_guard_never_writes_empty_result(tmp_path):
    out = tmp_path / "InvoiceExtract_Result.xlsx"
    out.write_bytes(b"old result")
    res = pipeline.run_invoice_batch(
        [PairRow("P1", pkl_path=_touch(tmp_path, "p.pdf"), status=STATUS_PKL_ONLY)], out
    )
    assert res.written is None and out.read_bytes() == b"old result"
    d = res.as_dict()
    assert d["ok"] is False and d["written"] is None and "nothing written" in d["error"]


def test_json_single_success_keeps_single_shape(tmp_path):
    out = tmp_path / "r.json"
    res = pipeline.run_invoice_batch(
        [PairRow("P1", inv_path=_touch(tmp_path, "a.pdf"), status=STATUS_INV_ONLY)],
        out, extract_row=_data,
    )
    assert res.written == out
    assert "header" in json.loads(out.read_text(encoding="utf-8"))


def test_notes_from_shipment_dedupe_are_returned(tmp_path, monkeypatch):
    import invoice_extractor.pairing as pairing_mod

    monkeypatch.setattr(pairing_mod, "dedupe_shared_packing_units", lambda xs: ["shared RB counted once"])
    res = pipeline.extract_rows(
        [PairRow("P1", inv_path=_touch(tmp_path, "a.pdf"), status=STATUS_INV_ONLY)], extract_row=_data
    )
    assert res.notes == ["shared RB counted once"]
    assert res.as_dict()["notes"] == ["shared RB counted once"]


def test_strip_customs_from_every_slot(tmp_path):
    inv, pkl, decl = (_touch(tmp_path, n) for n in ("inv.pdf", "pkl.pdf", "decl.pdf"))
    rows = [
        PairRow("P1", inv_path=inv, pkl_path=pkl, bl_path=decl, status=STATUS_INV_PKL),
        PairRow("P2", inv_path=decl, status=STATUS_INV_ONLY),
        PairRow("P3", bl_path=decl, status=STATUS_BL_ONLY),
    ]
    kept, removed = pipeline.strip_customs_declarations(rows, lambda p: p.name == "decl.pdf")
    assert removed == [decl]
    assert [r.pair_id for r in kept] == ["P1"]
    assert kept[0].bl_path is None and kept[0].status == STATUS_INV_PKL


def test_customs_row_never_reaches_extractor(tmp_path, monkeypatch):
    decl = _touch(tmp_path, "decl.pdf")
    monkeypatch.setattr(detect, "is_customs_declaration_file", lambda p: Path(p).name == "decl.pdf")
    called = []
    res = pipeline.extract_rows([PairRow("P1", inv_path=decl, status=STATUS_INV_ONLY)],
                                extract_row=lambda r, format_id=None: called.append(r))
    assert called == [] and res.customs_blocked == [decl] and not res.successes


def test_gui_and_cli_share_the_pipeline(tmp_path, monkeypatch):
    """Same rows -> same written workbook rows from both front ends."""
    from openpyxl import load_workbook

    import invoice_extractor.gui as gui
    import invoice_extractor.pairing as pairing_mod
    from invoice_extractor import cli
    from invoice_extractor.export import SUMMARY_SHEET

    a, b = _touch(tmp_path, "inv_a.pdf"), _touch(tmp_path, "inv_b.pdf")
    monkeypatch.setattr(pairing_mod, "extract_pair_row", _data)
    monkeypatch.setattr(gui, "extract_pair_row", _data)
    rows = pairing_mod.auto_pair([a, b], peek_text=False)
    g_out, c_out = tmp_path / "gui.xlsx", tmp_path / "cli.xlsx"
    gui._extract_pairs(rows, g_out)
    assert cli.main([str(a), str(b), "--out", str(c_out)]) == 0

    def summary(path):
        ws = load_workbook(path)[SUMMARY_SHEET]
        return [[c.value for c in r] for r in ws.iter_rows(min_row=2)]

    assert summary(g_out) == summary(c_out)


def test_cli_invoice_extract_skips_customs_declaration(tmp_path, monkeypatch, capsys):
    import invoice_extractor.pairing as pairing_mod
    from invoice_extractor import cli

    inv, decl = _touch(tmp_path, "inv.pdf"), _touch(tmp_path, "decl.pdf")
    monkeypatch.setattr(detect, "is_customs_declaration_file", lambda p: Path(p).name == "decl.pdf")
    seen = []
    monkeypatch.setattr(pairing_mod, "extract_pair_row", lambda r, format_id=None: seen.append(r) or _data(r))
    out = tmp_path / "r.xlsx"
    assert cli.main([str(inv), str(decl), "--out", str(out)]) == 0
    err = capsys.readouterr().err
    assert "decl.pdf" in err and "報單" in err
    assert all(decl not in (r.inv_path, r.pkl_path, r.bl_path) for r in seen)


def test_cli_only_customs_writes_nothing(tmp_path, monkeypatch, capsys):
    from invoice_extractor import cli

    decl = _touch(tmp_path, "decl.pdf")
    monkeypatch.setattr(detect, "is_customs_declaration_file", lambda p: True)
    out = tmp_path / "r.xlsx"
    assert cli.main([str(decl), "--out", str(out)]) == 1
    assert not out.exists()
    assert "customs declarations" in capsys.readouterr().err


def test_display_error_fails_only_that_unit(tmp_path):
    a, b = _touch(tmp_path, "a.pdf"), _touch(tmp_path, "b.pdf")
    rows = [PairRow("P1", inv_path=a, status=STATUS_INV_ONLY), PairRow("P2", inv_path=b, status=STATUS_INV_ONLY)]
    seen = []

    def on_row(o):
        seen.append((o.kind, o.row.pair_id))
        if o.kind == pipeline.OK and o.row.pair_id == "P1":
            raise UnicodeEncodeError("cp950", "x", 0, 1, "illegal multibyte sequence")

    res = pipeline.extract_rows(rows, extract_row=_data, on_row=on_row)
    assert [d["header"]["invoice_no"] for d in res.successes] == ["b"]
    assert len(res.failures) == 1 and res.failures[0]["source_file"] == str(a)
    assert seen == [(pipeline.OK, "P1"), (pipeline.FAILED, "P1"), (pipeline.OK, "P2")]
    assert [o.kind for o in res.outcomes] == [pipeline.FAILED, pipeline.OK]
    assert len(res.summaries) == 2 and res.display_errors


def test_strip_customs_does_not_mutate_callers_rows(tmp_path):
    inv, decl = _touch(tmp_path, "inv.pdf"), _touch(tmp_path, "decl.pdf")
    row = PairRow("P1", inv_path=inv, bl_path=decl, status=STATUS_INV_ONLY)
    kept, removed = pipeline.strip_customs_declarations([row], lambda p: p.name == "decl.pdf")
    assert row.bl_path == decl  # GUI list unchanged
    assert kept[0] is not row and kept[0].bl_path is None and removed == [decl]


def test_missing_hard_fails_only_that_unit(tmp_path):
    a, b = _touch(tmp_path, "a.pdf"), _touch(tmp_path, "b.pdf")
    rows = [PairRow("P1", inv_path=a, status=STATUS_INV_ONLY), PairRow("P2", inv_path=b, status=STATUS_INV_ONLY)]

    def extract(row, format_id=None):
        d = _data(row, format_id=format_id)
        if row.pair_id == "P1":
            d.pop("_hard")
        return d

    res = pipeline.extract_rows(rows, extract_row=extract)
    assert len(res.failures) == 1 and len(res.successes) == 1
    assert res.as_dict()["display_errors"] == []
